/*
 * Bookmarklet entry point. The build concatenates src/extract/extract.js
 * before this file, wraps both in a function, and replaces
 * __NEXT_ROLE_ORIGIN__ with the next-role origin as a JSON string.
 * Follow the rules at the top of extract.js: block comments only, a
 * semicolon after every statement, and never two slashes in a row.
 */

var nextRoleOrigin = __NEXT_ROLE_ORIGIN__;
var nextRoleWindowName = "next-role-import";
var nextRoleWidth = 480;
var nextRoleHeight = 800;

function nextRoleImportUrl(fields) {
  var url = new URL("jobs/import/", nextRoleOrigin + "/");
  Object.keys(fields).forEach(function (key) {
    if (fields[key]) {
      url.searchParams.set(key, fields[key]);
    }
  });
  return url.href;
}

/* Place the popup to the right of the browser window, or against the right
   edge of the screen when there is no room. Browsers may adjust this. */
function nextRoleFeatures(win) {
  var screenLeft = win.screen.availLeft || 0;
  var screenTop = win.screen.availTop || 0;
  var maxLeft = screenLeft + win.screen.availWidth - nextRoleWidth;
  var left = Math.min(win.screenX + win.outerWidth, maxLeft);
  var height = Math.min(nextRoleHeight, win.screen.availHeight);
  return [
    "popup=yes",
    "width=" + nextRoleWidth,
    "height=" + height,
    "left=" + Math.max(left, screenLeft),
    "top=" + Math.max(win.screenY, screenTop)
  ].join(",");
}

function nextRoleOpen(win) {
  var url = nextRoleImportUrl(nextRoleExtract(win));
  var opened = win.open(url, nextRoleWindowName, nextRoleFeatures(win));
  if (!opened) {
    opened = win.open(url, "_blank");
  }
  if (!opened) {
    win.alert(
      "next-role could not open the import window. " +
      "Allow pop-ups for this site and try again."
    );
    return;
  }
  if (opened.focus) {
    opened.focus();
  }
}

nextRoleOpen(window);
