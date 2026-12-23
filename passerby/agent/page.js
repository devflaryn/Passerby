// Runs inside a page, in a sandbox the page cannot see. browser.py calls it with
// an operation name and its arguments: `op` and `a`.
//
// Elements are named ref_1, ref_2, ... and keep their name until the page goes.
const state = globalThis.passerby ??= { next: 1, elements: new Map(), names: new WeakMap() };

const refOf = el => {
  if (!state.names.has(el)) {
    const name = `ref_${state.next++}`;
    state.names.set(el, name);
    state.elements.set(name, new WeakRef(el));
  }
  return state.names.get(el);
};
const find = ref => {
  const el = state.elements.get(ref)?.deref();
  if (!el?.isConnected) throw new Error(`${ref} is no longer on the page. Read the page again.`);
  return el;
};
const tidy = (text, max = 200) => {
  text = (text ?? "").replace(/\s+/g, " ").trim();
  return text.length > max ? text.slice(0, max) + "…" : text;
};

const ROLES = {
  A: "link", BUTTON: "button", SELECT: "combobox", TEXTAREA: "textbox", SUMMARY: "button", IMG: "image",
  NAV: "navigation", MAIN: "main", HEADER: "banner", FOOTER: "contentinfo", ASIDE: "complementary",
  FORM: "form", UL: "list", OL: "list", LI: "listitem", TABLE: "table", TR: "row", TD: "cell", TH: "columnheader",
  DIALOG: "dialog", IFRAME: "iframe", VIDEO: "video", AUDIO: "audio", LABEL: "label", OPTION: "option",
  H1: "heading", H2: "heading", H3: "heading", H4: "heading", H5: "heading", H6: "heading",
};
const INPUTS = { checkbox: "checkbox", radio: "radio", range: "slider", number: "spinbutton", search: "searchbox",
  button: "button", submit: "button", reset: "button", image: "button", file: "file", color: "color" };
const roleOf = el => el.getAttribute("role")
  || (el.localName === "input" ? INPUTS[el.type] ?? "textbox" : ROLES[el.tagName])
  || (el.isContentEditable && !el.parentElement?.isContentEditable ? "textbox" : "");
const ACTIVE = new Set(["link", "button", "combobox", "textbox", "checkbox", "radio", "slider", "spinbutton",
  "searchbox", "file", "color", "tab", "menuitem", "menuitemcheckbox", "menuitemradio", "option", "switch",
  "treeitem", "iframe", "video", "audio"]);
const interactive = (el, role) => el.localName !== "option" && (ACTIVE.has(role) || el.hasAttribute("onclick")
  || (el.tabIndex >= 0 && el.hasAttribute("tabindex")));

const byIds = (el, ids) => ids.split(/\s+/).map(id => el.getRootNode().getElementById?.(id)?.textContent ?? "").join(" ");
const nameOf = (el, role) => {
  const labelled = el.getAttribute("aria-labelledby");
  return tidy((labelled && byIds(el, labelled)) || el.getAttribute("aria-label")
    || (el.labels?.length && [...el.labels].map(l => l.textContent).join(" "))
    || el.getAttribute("alt") || el.getAttribute("placeholder")
    || (el.localName === "input" && ["submit", "button", "reset"].includes(el.type) && el.value)
    || (["link", "button", "heading", "tab", "menuitem", "option", "label", "switch", "treeitem", "cell",
         "columnheader", "checkbox", "radio"].includes(role) || interactive(el, role)
        ? (el.localName === "select" || el.localName === "textarea" ? "" : el.innerText ?? el.textContent) : "")
    || el.getAttribute("title") || el.getAttribute("name") || el.querySelector?.("img[alt]")?.alt);
};
const visible = el => el.localName === "option" || el.checkVisibility({ visibilityProperty: true, opacityProperty: false });
const childrenOf = el => el.localName === "slot" && el.assignedNodes().length ? el.assignedNodes()
  : (el.shadowRoot ?? el).childNodes;

function describe(el, role) {
  const bits = [role || el.localName], name = nameOf(el, role);
  if (name) bits.push(JSON.stringify(name));
  bits.push(`[${refOf(el)}]`);
  if (role === "heading") bits.push(`level=${el.getAttribute("aria-level") ?? el.tagName[1]}`);
  if (el.localName === "a" && el.href) bits.push(`href=${tidy(el.href, 120)}`);
  if (el.localName === "input" && el.type === "password") { if (el.value) bits.push("(filled)"); }
  else if (el.localName === "select") bits.push(`value=${JSON.stringify([...el.selectedOptions].map(o => o.text).join(", "))}`);
  else if (["input", "textarea"].includes(el.localName) && el.value && !["submit", "button", "checkbox", "radio"].includes(el.type))
    bits.push(`value=${JSON.stringify(tidy(el.value))}`);
  if (el.checked || el.getAttribute("aria-checked") === "true") bits.push("checked");
  if (el.disabled || el.getAttribute("aria-disabled") === "true") bits.push("disabled");
  if (el.getAttribute("aria-expanded")) bits.push(`expanded=${el.getAttribute("aria-expanded")}`);
  if (el.getAttribute("aria-selected") === "true") bits.push("selected");
  if (el.getRootNode().activeElement === el) bits.push("focused");
  return bits.join(" ");
}

const SKIP = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "HEAD", "META", "LINK"]);
const NAMED_ONLY = new Set(["list", "listitem", "row", "table", "form", "cell", "label", "image"]);

function tree({ onlyActive, depth, root }) {
  const lines = [], frames = [];
  const walk = (node, level, inside) => {
    if (node.nodeType === 3) {
      const text = tidy(node.data, 500);
      if (text && !onlyActive && !inside) lines.push("  ".repeat(level) + "text " + JSON.stringify(text));
      return;
    }
    if (node.nodeType !== 1 || SKIP.has(node.tagName) || node.getAttribute("aria-hidden") === "true" || !visible(node)) return;
    const role = roleOf(node), active = interactive(node, role);
    let next = level, covered = inside;
    // A label that names a field adds nothing: the field is listed with that name.
    if (active || (!onlyActive && role && !["presentation", "none"].includes(role) && !node.control
        && !(NAMED_ONLY.has(role) && !nameOf(node, role)))) {
      lines.push("  ".repeat(level) + describe(node, role));
      if (role === "iframe") { frames.push({ ref: refOf(node), line: lines.length - 1, level }); return; }
      if (!onlyActive) next++;
      covered ||= ["link", "button", "heading", "tab", "option", "menuitem", "label", "cell", "columnheader"].includes(role);
    }
    if (node.localName === "svg" || next - baseLevel >= depth) return;
    for (const child of childrenOf(node)) walk(child, next, covered);
  };
  const baseLevel = 0;
  walk(root ? find(root) : document.body ?? document.documentElement, 0, false);
  return { lines, frames };
}

// Uses the page's own setter, so frameworks such as React notice the change.
function setValue(el, value) {
  const proto = Object.getPrototypeOf(el);
  Object.getOwnPropertyDescriptor(proto, "value").set.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
}

const operations = {
  tree,

  // Where to click an element, relative to this frame, and what would get the click.
  point({ ref }) {
    const el = find(ref);
    el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    const box = [...el.getClientRects()].find(r => r.width && r.height);
    if (!box) throw new Error(`${ref} is not visible.`);
    const x = Math.min(Math.max(box.x + box.width / 2, 0), innerWidth - 1);
    const y = Math.min(Math.max(box.y + box.height / 2, 0), innerHeight - 1);
    let top = document.elementFromPoint(x, y);
    while (top?.shadowRoot?.elementFromPoint(x, y) && top.shadowRoot.elementFromPoint(x, y) !== top)
      top = top.shadowRoot.elementFromPoint(x, y);
    const same = !top || el.contains(top) || top.contains(el) || [...(el.labels ?? [])].some(l => l.contains(top));
    return { x, y, label: tidy(describe(el, roleOf(el)), 80), short: nameOf(el, roleOf(el)) || roleOf(el), coveredBy: same ? null : describe(top, roleOf(top)) };
  },

  frameOffset({ ref }) {
    const el = find(ref), box = el.getBoundingClientRect(), style = getComputedStyle(el);
    return { x: box.x + el.clientLeft + parseFloat(style.paddingLeft), y: box.y + el.clientTop + parseFloat(style.paddingTop) };
  },

  // The iframe at a position, or the one holding the keyboard focus, if any.
  frameAt({ x, y }) {
    let el = x === undefined ? document.activeElement : document.elementFromPoint(x, y);
    while (el?.shadowRoot) {
      const inner = x === undefined ? el.shadowRoot.activeElement : el.shadowRoot.elementFromPoint(x, y);
      if (!inner || inner === el) break;
      el = inner;
    }
    return el?.localName === "iframe" ? { ref: refOf(el), ...operations.frameOffset({ ref: refOf(el) }) } : null;
  },

  // Call the first before turning the wheel and the second after. Resolves to whether
  // anything moved, or the page used the wheel itself, as maps do.
  expectScroll() {
    state.scrolled = new Promise(done => {
      let quiet = setTimeout(() => done(false), 1000);
      addEventListener("wheel", e => { if (e.defaultPrevented) done(true); }, { passive: true, once: true });
      addEventListener("scroll", () => { clearTimeout(quiet); quiet = setTimeout(() => done(true), 1500); }, { capture: true, once: true });
      addEventListener("scrollend", () => done(true), { capture: true, once: true });
    });
  },
  scrolled: () => state.scrolled,

  // When a frame has nowhere left to scroll, what surrounds it scrolls instead, as it
  // would for a person. Returns whether anything did.
  scrollAround({ ref, dx, dy }) {
    for (let el = find(ref); el; el = el.parentElement ?? el.getRootNode().host) {
      const root = el === document.documentElement, style = getComputedStyle(el);
      if (!root && !/auto|scroll/.test(dy ? style.overflowY : style.overflowX)) continue;
      const target = root ? document.scrollingElement : el, before = [target.scrollLeft, target.scrollTop];
      target.scrollBy({ left: dx, top: dy, behavior: "instant" });
      if (target.scrollLeft !== before[0] || target.scrollTop !== before[1]) return true;
    }
    return false;
  },

  element: ({ ref }) => find(ref),

  // For scripts: the refs matching a selector, visible ones first. See docs/SCRIPTS.md.
  locate({ selector }) {
    const all = root => [...root.querySelectorAll("*")].flatMap(el => el.shadowRoot ? [el, ...all(el.shadowRoot)] : [el]);
    const [, kind, wanted] = selector.match(/^(text|label|xpath)=([^]*)$/) ?? [null, selector.startsWith("//") ? "xpath" : "css", selector];
    const same = text => tidy(text, 1e6).toLowerCase(), goal = same(wanted);
    let found;
    if (kind === "xpath") {
      const result = document.evaluate(wanted, document, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
      found = Array.from({ length: result.snapshotLength }, (_, i) => result.snapshotItem(i)).filter(n => n.nodeType === 1);
    } else if (kind === "css") {
      document.createDocumentFragment().querySelector(wanted); // reports a mistake in the selector
      found = all(document).filter(el => el.matches(wanted));
    } else {
      // An exact match wins over a partial one, and an inner element over what surrounds it.
      const textOf = kind === "text"
        ? el => SKIP.has(el.tagName) ? "" : el.localName === "input" ? (["submit", "button", "reset"].includes(el.type) ? el.value : "") : el.innerText
        : el => ["input", "select", "textarea"].includes(el.localName) || el.isContentEditable ? nameOf(el, roleOf(el)) : "";
      const named = all(document.body ?? document).map(el => [el, same(textOf(el))]).filter(([, text]) => text.includes(goal));
      const exact = named.filter(([, text]) => text === goal);
      found = (exact.length ? exact : named).map(([el]) => el);
      found = found.filter(el => !found.some(other => other !== el && el.contains(other)));
    }
    const shown = found.filter(visible);
    return { refs: [...shown, ...found.filter(el => !shown.includes(el))].map(refOf), visible: shown.length };
  },

  look({ ref }) {
    const el = find(ref);
    return { text: (el.innerText ?? el.textContent).trim(), value: el.type === "checkbox" || el.type === "radio" ? el.checked : el.value ?? null,
      disabled: Boolean(el.disabled) || el.getAttribute("aria-disabled") === "true",
      attributes: Object.fromEntries([...el.attributes].map(a => [a.name, a.value])), href: el.href ?? null, src: el.src ?? null };
  },
  size: () => ({ width: innerWidth, height: innerHeight, title: document.title, url: location.href }),

  fill({ ref, value }) {
    const named = find(ref), el = named.control ?? named; // a label stands for its field
    if (el.disabled || el.readOnly) throw new Error(`${ref} cannot be edited.`);
    el.scrollIntoView({ block: "center", behavior: "instant" });
    el.focus();
    if (el.localName === "select") {
      const wanted = (Array.isArray(value) ? value : [value]).map(String);
      const options = [...el.options].filter(o => wanted.includes(o.value) || wanted.includes(o.text.trim()));
      if (!options.length) throw new Error(`No such option. Available: ${[...el.options].map(o => o.text.trim()).join(", ")}`);
      for (const o of el.options) o.selected = options.includes(o);
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    } else if (["checkbox", "radio"].includes(el.type)) {
      if (el.checked !== (value === true || value === "true")) el.click();
    } else if (el.type === "file") {
      throw new Error("Use file_upload for file fields.");
    } else if (["input", "textarea"].includes(el.localName)) {
      setValue(el, String(value));
      if (el.value !== String(value)) return `Set, but the field now reads ${JSON.stringify(tidy(el.value))}.`;
    } else if (el.isContentEditable) {
      getSelection().selectAllChildren(el);
      document.execCommand("insertText", false, String(value));
    } else throw new Error(`${ref} is not a form field.`);
    return `Set ${describe(el, roleOf(el))}`;
  },

  text() {
    const main = document.querySelector("article, main, [role=main]");
    const text = (main?.innerText.trim().length > 200 ? main : document.body)?.innerText ?? "";
    return text.replace(/\n{3,}/g, "\n\n").trim();
  },
};
return await operations[op](a);
