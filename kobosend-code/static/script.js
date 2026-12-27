// The send page: warn about large uploads before they start, and show when one is running

const form = document.querySelector("#send-form");
const button = form.querySelector("button");
const tooLarge = document.querySelector("#too-large");

form.addEventListener("submit", (event) => {
    const files = [...form.elements.files.files];
    const total = files.reduce((sum, file) => sum + file.size, 0);

    // The server checks this too, but only after part of the upload has been sent
    if (total > Number(form.dataset.maxBytes)) {
        event.preventDefault();
        tooLarge.hidden = false;
        return;
    }

    tooLarge.hidden = true;
    button.disabled = true;
    button.textContent = "Sending…";
});

// Going back to this page can show it exactly as it was left, so reset the button
window.addEventListener("pageshow", () => {
    button.disabled = false;
    button.textContent = "Send";
});
