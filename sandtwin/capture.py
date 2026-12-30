"""Browser-side scripts: DOM snapshotting and human-action recording.

SNAPSHOT_JS returns a self-contained, script-free HTML document of the current page:
all same-origin CSS rules are inlined into one <style>, scripts/handlers/iframes are removed,
and live form values are written back as attributes (password fields are always blanked).

RECORDER_JS is injected with ``add_init_script``. It listens in the capture phase to the same
trusted input events a human produces (click, change, submit, Enter) and reports each one with a
stable selector through the ``__sandtwin_push`` binding. Automated recordings in tests drive the page
with real Playwright input, so the recorder sees exactly the events a person would generate.
"""

SELECTOR_JS = r"""
(() => {
  if (window.__sandtwinSelector) return;
  const esc = (s) => (window.CSS && CSS.escape) ? CSS.escape(s) : s.replace(/[^\w-]/g, '\\$&');
  function unique(sel) { try { return document.querySelectorAll(sel).length === 1; } catch (e) { return false; } }
  window.__sandtwinSelector = function (el) {
    if (!el || el.nodeType !== 1) return null;
    if (el.id && unique('#' + esc(el.id))) return '#' + esc(el.id);
    for (const a of ['data-testid', 'data-test', 'name', 'aria-label']) {
      const v = el.getAttribute(a);
      if (v) { const s = el.tagName.toLowerCase() + '[' + a + '="' + v.replace(/"/g, '\\"') + '"]'; if (unique(s)) return s; }
    }
    if ((el.tagName === 'A' || el.tagName === 'BUTTON') && el.textContent.trim()) {
      const t = el.textContent.trim().slice(0, 60);
      const same = [...document.querySelectorAll(el.tagName)].filter(x => x.textContent.trim().slice(0, 60) === t);
      if (same.length === 1) return el.tagName.toLowerCase() + ':text-is("' + t.replace(/"/g, '\\"') + '")';
    }
    if (el.tagName === 'INPUT' && el.type === 'submit' && el.value) {
      const s = 'input[type="submit"][value="' + el.value.replace(/"/g, '\\"') + '"]';
      if (unique(s)) return s;
    }
    const parts = [];
    let cur = el;
    while (cur && cur.nodeType === 1 && cur !== document.documentElement) {
      let part = cur.tagName.toLowerCase();
      if (cur.id && unique('#' + esc(cur.id))) { parts.unshift('#' + esc(cur.id)); break; }
      const parent = cur.parentElement;
      if (parent) {
        const sib = [...parent.children].filter(c => c.tagName === cur.tagName);
        if (sib.length > 1) part += ':nth-of-type(' + (sib.indexOf(cur) + 1) + ')';
      }
      parts.unshift(part);
      cur = parent;
    }
    return parts.join(' > ');
  };
})();
"""

SNAPSHOT_JS = r"""
() => {
  const doc = document.documentElement.cloneNode(true);
  // write live form state back into attributes (passwords always blanked)
  const live = document.querySelectorAll('input, textarea, select');
  const cloned = doc.querySelectorAll('input, textarea, select');
  live.forEach((el, i) => {
    const c = cloned[i]; if (!c) return;
    if (el.tagName === 'INPUT') {
      if (el.type === 'password') { c.setAttribute('value', ''); return; }
      if (el.type === 'checkbox' || el.type === 'radio') { if (el.checked) c.setAttribute('checked', ''); else c.removeAttribute('checked'); return; }
      if (el.type !== 'submit' && el.type !== 'button' && el.type !== 'hidden') c.setAttribute('value', el.value || '');
    } else if (el.tagName === 'TEXTAREA') { c.textContent = el.value || ''; }
  });
  // inline CSS
  let css = '';
  for (const sheet of [...document.styleSheets]) {
    try { for (const r of [...sheet.cssRules]) css += r.cssText + '\n'; } catch (e) { /* cross-origin sheet: skipped, reported */ }
  }
  doc.querySelectorAll('script, noscript, iframe, object, embed, link[rel~="stylesheet"], link[rel~="preload"], link[rel~="modulepreload"], style, base, meta[http-equiv]').forEach(n => n.remove());
  const walker = document.createTreeWalker(doc, NodeFilter.SHOW_ELEMENT);
  let n = walker.currentNode;
  while (n) {
    for (const a of [...n.attributes]) {
      const name = a.name.toLowerCase();
      const v = (a.value || '').trim().toLowerCase();
      if (name.startsWith('on')) n.removeAttribute(a.name);
      else if ((name === 'href' || name === 'src' || name === 'action' || name === 'formaction' || name === 'xlink:href') && v.startsWith('javascript:')) n.removeAttribute(a.name);
      else if (name === 'srcdoc') n.removeAttribute(a.name);
    }
    n = walker.nextNode();
  }
  let head = doc.querySelector('head');
  if (!head) { head = document.createElement('head'); doc.insertBefore(head, doc.firstChild); }
  const style = document.createElement('style');
  style.setAttribute('data-sandtwin', 'inlined');
  style.textContent = css;
  head.appendChild(style);
  return { html: '<!doctype html>\n' + doc.outerHTML, url: location.href, title: document.title,
           viewport: { w: window.innerWidth, h: window.innerHeight } };
}
"""

RECORDER_JS = SELECTOR_JS + r"""
(() => {
  if (window.__sandtwinRecorder) return;
  window.__sandtwinRecorder = true;
  const push = (ev) => { try { window.__sandtwin_push && window.__sandtwin_push(ev); } catch (e) {} };
  const describe = (el) => {
    const r = el.getBoundingClientRect();
    return { selector: window.__sandtwinSelector(el), tag: el.tagName.toLowerCase(),
             name: el.getAttribute('name') || '', input_type: (el.getAttribute('type') || '').toLowerCase(),
             text: (el.innerText || el.value || '').trim().slice(0, 120),
             box: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)] };
  };
  document.addEventListener('click', (e) => {
    if (!e.isTrusted) return;
    const el = e.target.closest('a, button, input, select, textarea, label, [role="button"], [onclick]') || e.target;
    push({ type: 'click', url: location.href, t: Date.now(), ...describe(el) });
  }, true);
  document.addEventListener('change', (e) => {
    if (!e.isTrusted) return;
    const el = e.target;
    if (!el || !('value' in el)) return;
    push({ type: 'fill', url: location.href, t: Date.now(), value: el.type === 'password' ? '' : String(el.value), ...describe(el) });
  }, true);
  document.addEventListener('submit', (e) => {
    const f = e.target;
    push({ type: 'submit', url: location.href, t: Date.now(), method: (f.getAttribute('method') || 'get').toLowerCase(),
           action: f.action || location.href, ...describe(f) });
  }, true);
})();
"""

SET_OF_MARKS_JS = r"""
() => {
  document.querySelectorAll('[data-sandtwin-mark]').forEach(n => n.remove());
  const els = [...document.querySelectorAll('a[href], button, input:not([type="hidden"]), textarea, select, [role="button"], [role="link"]')]
    .filter(el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
      return r.width > 2 && r.height > 2 && s.visibility !== 'hidden' && s.display !== 'none' && r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth; });
  const marks = [];
  els.forEach((el, i) => {
    const r = el.getBoundingClientRect();
    const box = document.createElement('div');
    box.setAttribute('data-sandtwin-mark', String(i + 1));
    box.style.cssText = `position:fixed;left:${r.left}px;top:${r.top}px;width:${r.width}px;height:${r.height}px;outline:2px solid #E8431A;z-index:2147483647;pointer-events:none;`;
    const tag = document.createElement('span');
    tag.textContent = String(i + 1);
    tag.style.cssText = 'position:absolute;left:-2px;top:-14px;background:#E8431A;color:#fff;font:bold 11px/13px monospace;padding:0 3px;';
    box.appendChild(tag);
    document.body.appendChild(box);
    marks.push({ mark: i + 1, selector: window.__sandtwinSelector(el), tag: el.tagName.toLowerCase(),
                 text: (el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('placeholder') || '').trim().slice(0, 80),
                 input_type: (el.getAttribute('type') || '').toLowerCase(), name: el.getAttribute('name') || '' });
  });
  return marks;
}
"""

CLEAR_MARKS_JS = "() => document.querySelectorAll('[data-sandtwin-mark]').forEach(n => n.remove())"
