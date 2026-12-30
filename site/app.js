const copy = document.querySelector(".source button");
const url = document.querySelector("#url");
const label = copy.querySelector("span");
const statusLine = document.querySelector(".status");
let timer;

copy.hidden = false;
copy.addEventListener("click", async () => {
  clearTimeout(timer);
  try {
    await navigator.clipboard.writeText(url.textContent);
    label.textContent = "Copied";
    statusLine.textContent = "Source URL copied.";
  } catch {
    const range = document.createRange();
    range.selectNodeContents(url);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    statusLine.textContent = "Select the URL and choose Copy.";
  }
  timer = setTimeout(() => {
    label.textContent = "Copy";
    statusLine.textContent = "";
  }, 3000);
});
