/*
 * Shared job-page extractor for the next-role bookmarklet and extension.
 *
 * Plain ES2017 with no modules: the bookmarklet build concatenates this file
 * into a javascript: URL. Browsers drop newlines from bookmark URLs, so:
 *   - use block comments only, never line comments;
 *   - end every statement with a semicolon;
 *   - do not write two slashes in a row anywhere in this file.
 */

var NEXT_ROLE_MAX_FIELD = 200;

var NEXT_ROLE_TRACKING_PARAMS = [
  "gclid", "fbclid", "msclkid", "dclid", "mc_cid", "mc_eid", "_hsenc",
  "_hsmi", "gh_src", "lever-source", "lever-origin", "trk", "trackingId",
  "refId"
];

/* og:site_name values that name a job board, not the hiring company. */
var NEXT_ROLE_JOB_BOARD_NAMES = [
  "linkedin", "indeed", "glassdoor", "ziprecruiter", "monster", "dice",
  "greenhouse", "lever", "workday", "workable", "smartrecruiters",
  "icims", "jobvite", "bamboohr", "ashby", "governmentjobs", "usajobs",
  "wellfound", "built in", "simplyhired", "careerbuilder"
];

function nextRoleClean(value, doc) {
  var text;
  if (typeof value !== "string") {
    return "";
  }
  text = value;
  if (text.indexOf("&") !== -1) {
    /* Decode HTML entities that some sites leave in JSON-LD. A textarea
       never runs scripts or loads resources. */
    var area = doc.createElement("textarea");
    area.innerHTML = text;
    text = area.value;
  }
  text = text.replace(/\s+/g, " ").trim();
  return text.slice(0, NEXT_ROLE_MAX_FIELD);
}

function nextRoleHttpUrl(value) {
  var parsed;
  if (typeof value !== "string" || !value.trim()) {
    return "";
  }
  try {
    parsed = new URL(value.trim());
  } catch (error) {
    return "";
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return "";
  }
  return parsed.href;
}

/* Remove tracking parameters and plain fragments. Hash routes such as
   "#/jobs/123" or "#!/jobs/123" are kept because they identify the page. */
function nextRoleCleanPostingUrl(value) {
  var parsed;
  var removals = [];
  try {
    parsed = new URL(value);
  } catch (error) {
    return value;
  }
  parsed.searchParams.forEach(function (paramValue, key) {
    var lower = key.toLowerCase();
    if (lower.indexOf("utm_") === 0) {
      removals.push(key);
      return;
    }
    NEXT_ROLE_TRACKING_PARAMS.forEach(function (tracked) {
      if (lower === tracked.toLowerCase()) {
        removals.push(key);
      }
    });
  });
  removals.forEach(function (key) {
    parsed.searchParams.delete(key);
  });
  if (parsed.hash.indexOf("#/") !== 0 && parsed.hash.indexOf("#!") !== 0) {
    parsed.hash = "";
  }
  return parsed.href;
}

function nextRoleIsJobPosting(node) {
  var types;
  if (!node || typeof node !== "object") {
    return false;
  }
  types = Array.isArray(node["@type"]) ? node["@type"] : [node["@type"]];
  return types.some(function (type) {
    return typeof type === "string" && type.split(":").pop() === "JobPosting";
  });
}

/* Depth-first search through parsed JSON-LD for the first JobPosting. */
function nextRoleFindJobPosting(node, depth) {
  var found = null;
  if (!node || typeof node !== "object" || depth > 6) {
    return null;
  }
  if (nextRoleIsJobPosting(node)) {
    return node;
  }
  if (Array.isArray(node)) {
    node.some(function (item) {
      found = nextRoleFindJobPosting(item, depth + 1);
      return found !== null;
    });
    return found;
  }
  if (node["@graph"]) {
    return nextRoleFindJobPosting(node["@graph"], depth + 1);
  }
  return null;
}

function nextRoleJsonLd(doc) {
  var scripts = doc.querySelectorAll('script[type="application/ld+json"]');
  var i;
  var posting;
  for (i = 0; i < scripts.length; i += 1) {
    try {
      posting = nextRoleFindJobPosting(JSON.parse(scripts[i].textContent), 0);
    } catch (error) {
      posting = null;
    }
    if (posting) {
      return posting;
    }
  }
  return null;
}

function nextRoleOrganization(posting) {
  var org = posting && posting.hiringOrganization;
  if (Array.isArray(org)) {
    org = org[0];
  }
  if (typeof org === "string") {
    return { name: org, url: "" };
  }
  if (!org || typeof org !== "object") {
    return { name: "", url: "" };
  }
  var sameAs = Array.isArray(org.sameAs) ? org.sameAs[0] : org.sameAs;
  return {
    name: org.name,
    url: nextRoleHttpUrl(sameAs) || nextRoleHttpUrl(org.url)
  };
}

function nextRoleMeta(doc, property) {
  var element = doc.querySelector(
    'meta[property="' + property + '"], meta[name="' + property + '"]'
  );
  return element ? element.getAttribute("content") || "" : "";
}

function nextRoleIsJobBoard(name) {
  var lower = name.toLowerCase();
  return NEXT_ROLE_JOB_BOARD_NAMES.some(function (board) {
    return lower === board || lower.indexOf(board + " ") === 0;
  });
}

/*
 * Return {url, title, company, company_url} for the page. Missing values are
 * empty strings; the import page is where the user corrects them.
 */
function nextRoleExtract(win) {
  var doc = win.document;
  var posting = nextRoleJsonLd(doc);
  var org = nextRoleOrganization(posting);
  var selection = win.getSelection ? String(win.getSelection()) : "";
  var title = "";
  var company = nextRoleClean(org.name, doc);
  var siteName;

  selection = nextRoleClean(selection, doc);
  if (selection && selection.length < NEXT_ROLE_MAX_FIELD) {
    title = selection;
  }
  if (!title && posting) {
    title = nextRoleClean(posting.title || posting.name, doc);
  }
  if (!title) {
    title = nextRoleClean(nextRoleMeta(doc, "og:title"), doc);
  }
  if (!title) {
    title = nextRoleClean(doc.title, doc);
  }
  if (!company) {
    siteName = nextRoleClean(nextRoleMeta(doc, "og:site_name"), doc);
    if (siteName && !nextRoleIsJobBoard(siteName)) {
      company = siteName;
    }
  }
  return {
    url: nextRoleCleanPostingUrl(win.location.href),
    title: title,
    company: company,
    company_url: org.url
  };
}
