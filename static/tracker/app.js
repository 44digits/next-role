// Tell the server the browser's time zone so it shows and reads times in it.
(() => {
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  if (zone) {
    document.cookie =
      `tz=${zone}; path=/; max-age=31536000; SameSite=Lax`;
  }
})();

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-close-window]").forEach((button) => {
    button.addEventListener("click", () => {
      window.close();
      // Browsers only let scripts close windows that scripts opened. If the
      // import page was opened as a normal tab, go to the board instead.
      setTimeout(() => window.location.assign("/"), 200);
    });
  });

  const dialog = document.querySelector("#quick-interaction-dialog");
  const contactSelect = dialog?.querySelector("[name=contact]");
  const jobSelect = dialog?.querySelector("[name=job]");
  const occurredAtInput = dialog?.querySelector("[name=occurred_at]");

  // Value for a datetime-local input: the browser's local time, to the minute.
  const localDateTimeValue = (date) => {
    const pad = (number) => String(number).padStart(2, "0");
    return (
      `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}` +
      `T${pad(date.getHours())}:${pad(date.getMinutes())}`
    );
  };

  document.querySelectorAll("[data-open-interaction]").forEach((button) => {
    button.addEventListener("click", () => {
      if (!dialog) return;
      if (occurredAtInput) {
        occurredAtInput.value = localDateTimeValue(new Date());
      }
      if (button.dataset.contactId) {
        contactSelect.value = button.dataset.contactId;
      }
      if (button.dataset.jobId) {
        jobSelect.value = button.dataset.jobId;
      }
      dialog.showModal();
    });
  });

  dialog?.querySelectorAll("[data-close-interaction]").forEach((button) => {
    button.addEventListener("click", () => dialog.close());
  });

  let draggedCard = null;
  document.querySelectorAll("[data-job-card]").forEach((card) => {
    card.addEventListener("dragstart", (event) => {
      draggedCard = card;
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", card.dataset.jobId);
      card.classList.add("dragging");
    });
    card.addEventListener("dragend", () => {
      card.classList.remove("dragging");
      draggedCard = null;
    });
  });
  document.querySelectorAll("[data-status-column]").forEach((column) => {
    column.addEventListener("dragover", (event) => {
      event.preventDefault();
      event.dataTransfer.dropEffect = "move";
      column.classList.add("drop-target");
    });
    column.addEventListener("dragleave", () => {
      column.classList.remove("drop-target");
    });
    column.addEventListener("drop", (event) => {
      event.preventDefault();
      column.classList.remove("drop-target");
      if (!draggedCard || draggedCard.closest("[data-status-column]") === column) {
        return;
      }
      const statusInput = draggedCard.querySelector("[name=status]");
      const form = draggedCard.querySelector("[data-status-form]");
      if (statusInput && form) {
        statusInput.value = column.dataset.statusColumn;
        form.requestSubmit();
      }
    });
  });
});
