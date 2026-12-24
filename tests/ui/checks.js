// Layout checks run in the page. Returns a list of problems (empty = fine).
// root: an element to check inside (default: the whole page). Things meant to scroll sideways are listed in SIDEWAYS.
(root) => {
  const SIDEWAYS = '.st-chips, .lane-cards, .pq-list, .pq-cards, .pq-cols, .mode-seg, .size-seg, .cam-strip';
  const out = [];
  const vw = document.documentElement.clientWidth, vh = innerHeight;
  const scope = root || document.body;
  if (!root && document.documentElement.scrollWidth > vw + 1)
    out.push(`page scrolls sideways (${document.documentElement.scrollWidth}px in a ${vw}px window)`);
  const name = (el) => el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') +
    (typeof el.className === 'string' && el.className ? '.' + el.className.trim().split(/\s+/).slice(0, 2).join('.') : '');
  for (const el of scope.querySelectorAll('*')) {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || el.closest('[hidden]')) continue;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    if (el.children.length === 0 && el.textContent.trim() && el.scrollWidth > el.clientWidth + 2 &&
        cs.overflowX !== 'visible' && cs.textOverflow !== 'ellipsis' && !['INPUT', 'SELECT', 'TEXTAREA', 'OPTION'].includes(el.tagName))
      out.push(`text cut off: ${name(el)} "${el.textContent.trim().slice(0, 30)}"`);
    // a scroll bar nobody asked for: a box that scrolls sideways (outside the lanes/strips made for that)
    if (['auto', 'scroll'].includes(cs.overflowX) && el.scrollWidth > el.clientWidth + 2 && !el.matches(SIDEWAYS) && !['TEXTAREA', 'SELECT'].includes(el.tagName))
      out.push(`sideways scroll bar: ${name(el)} (${el.scrollWidth}>${el.clientWidth})`);
    if (r.right > vw + 1 && cs.position !== 'fixed' && !el.closest(SIDEWAYS))
      out.push(`past the right edge: ${name(el)} (right ${Math.round(r.right)} > ${vw})`);
    if (r.left < -1 && cs.position !== 'fixed' && !el.closest(SIDEWAYS) && !el.closest('.top.folded, [aria-hidden=true]'))
      out.push(`past the left edge: ${name(el)} (left ${Math.round(r.left)})`);
  }
  return [...new Set(out)].slice(0, 20);
}
