// Runs in the browser's own window, outside every page. browser.py calls it with
// an operation name and its arguments: `op` and `a`.
const win = Services.wm.getMostRecentWindow("navigator:browser"), doc = win.document;
const html = name => doc.createElementNS("http://www.w3.org/1999/xhtml", name);
const browser = win.gBrowser.selectedBrowser;

// The agent's pointer. It is drawn over the page, not in it, so sites cannot
// detect it, screenshots do not include it, and it never blocks a click.
function pointer() {
  let el = doc.getElementById("passerby-cursor");
  if (!el) {
    el = html("div");
    el.id = "passerby-cursor";
    el.style.cssText = "position:fixed;left:0;top:0;z-index:2147483647;pointer-events:none;opacity:0;"
      + "transition:transform .18s cubic-bezier(.2,.8,.3,1),opacity .2s;";
    el.append(...["ring", "arrow", "label"].map(part => {
      const piece = html("div");
      piece.className = part;
      return piece;
    }));
    const [ring, arrow, label] = el.children;
    ring.style.cssText = "position:absolute;left:-16px;top:-16px;width:32px;height:32px;border-radius:50%;"
      + "border:3px solid oklch(65% .16 var(--pb-hue));opacity:0;";
    arrow.style.cssText = "position:absolute;left:0;top:0;width:22px;height:26px;background:white;"
      + "filter:drop-shadow(0 1px 3px rgb(0 0 0/.5));clip-path:path('M0 0 L0 20 L5.5 15.5 L9 24 L13 22.3 L9.5 14 L16.5 13.5 Z');";
    const inner = html("div");
    inner.style.cssText = "position:absolute;left:2px;top:3.5px;width:16px;height:22px;"
      + "background:oklch(55% .16 var(--pb-hue));clip-path:path('M0 0 L0 13 L4 9.6 L7.6 18 L8.8 17.5 L5.2 9 L10.5 8.8 Z');";
    arrow.append(inner);
    label.style.cssText = "position:absolute;left:16px;top:20px;white-space:nowrap;max-width:260px;overflow:hidden;"
      + "text-overflow:ellipsis;font:600 12px system-ui;color:white;background:oklch(40% .1 var(--pb-hue));"
      + "border-radius:6px;padding:3px 7px;";
    doc.documentElement.append(el);
  }
  return el;
}

const operations = {
  // Show a tab without bringing the window in front of the person's other work.
  select({ handle }) {
    const { NavigableManager } = ChromeUtils.importESModule("chrome://remote/content/shared/NavigableManager.sys.mjs");
    for (const w of Services.wm.getEnumerator("navigator:browser")) {
      for (const tab of w.gBrowser.tabs) {
        if (NavigableManager.getIdForBrowser(tab.linkedBrowser) === handle) {
          w.gBrowser.selectedTab = tab;
          return true;
        }
      }
    }
    return false;
  },

  // Move the pointer to a page position and wait until it has arrived.
  async move({ x, y, label }) {
    const el = pointer(), box = browser.getBoundingClientRect(), zoom = browser.fullZoom;
    const first = el.style.opacity !== "1";
    el.style.transform = `translate(${box.x + x * zoom}px, ${box.y + y * zoom}px)`;
    el.style.opacity = "1";
    el.children[2].textContent = label || "Agent";
    win.clearTimeout(win.passerbyFade);
    win.passerbyFade = win.setTimeout(() => { el.style.opacity = "0"; }, 15000);
    await new Promise(done => win.setTimeout(done, first ? 60 : 190));
  },

  loading: () => Boolean(browser.webProgress?.isLoadingDocument),

  press() {
    pointer().children[0].animate(
      [{ opacity: 1, transform: "scale(.3)" }, { opacity: 0, transform: "scale(1.5)" }], { duration: 450, easing: "ease-out" });
  },

  // A picture of the page at `scale` image pixels per page pixel.
  async capture({ region, scale }) {
    const page = browser.browsingContext.currentWindowGlobal;
    let area = null;
    if (region) {
      const [x0, y0, x1, y1] = region;
      const at = { x: a.scrollX, y: a.scrollY };
      area = new win.DOMRect(at.x + x0, at.y + y0, x1 - x0, y1 - y0);
    }
    const bitmap = await page.drawSnapshot(area, scale * browser.fullZoom, "white");
    const canvas = html("canvas");
    [canvas.width, canvas.height] = [bitmap.width, bitmap.height];
    canvas.getContext("2d").drawImage(bitmap, 0, 0);
    bitmap.close();
    return { data: canvas.toDataURL("image/png").split(",")[1], width: canvas.width, height: canvas.height };
  },
};
return await operations[op](a);
