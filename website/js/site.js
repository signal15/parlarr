// Parlarr landing page. Progressive enhancement only: every word of content is in the HTML.
(() => {
  const root = document.documentElement;
  root.classList.add('js');
  const still = matchMedia('(prefers-reduced-motion: reduce)');
  const say = document.getElementById('say'); // one polite live region for the whole page
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };

  // Section cues and the rows of "Works with your stack" colour in as they reach the viewport
  // (without JS they are drawn coloured).
  const io = new IntersectionObserver((es) => es.forEach((e) => {
    if (e.isIntersecting) { e.target.classList.add('on'); io.unobserve(e.target); }
  }), { rootMargin: '0px 0px -8% 0px' });
  document.querySelectorAll('.sec .cue, .credits > div').forEach((c) => io.observe(c));

  // ---------------------------------------------------------------- the live screen
  // Invented French lines from the copy deck, split into tokens the way Parlarr splits them
  // (on spaces, so a "?" is a token of its own with no gloss). Colours follow the palette in order.
  const LINES = [
    [[['C’est', 'it is'], ['pas', 'not'], ['grave,', 'serious'], ['on', 'we'], ['prendra', 'will-take'], ['le', 'the'], ['prochain', 'next'], ['train.', 'train']], 'No big deal, we’ll catch the next train.'],
    [[['Attends,', 'wait'], ['j’ai', 'I-have'], ['oublié', 'forgotten'], ['mes', 'my'], ['clés', 'keys'], ['dans', 'in'], ['la', 'the'], ['voiture.', 'car']], 'Hang on, I left my keys in the car.'],
    [[['Il', 'it'], ['pleut', 'rains'], ['encore,', 'again'], ['prends', 'take'], ['ton', 'your'], ['parapluie.', 'umbrella']], 'It’s raining again, take your umbrella.'],
    [[['Elle', 'she'], ['chante', 'sings'], ['très', 'very'], ['bien,', 'well'], ['mais', 'but'], ['elle', 'she'], ['est', 'is'], ['timide.', 'shy']], 'She sings really well, but she’s shy.'],
    [[['Le', 'the'], ['marché', 'market'], ['ouvre', 'opens'], ['à', 'at'], ['huit', 'eight'], ['heures', 'hours'], ['le', 'on'], ['samedi.', 'Saturday']], 'The market opens at eight on Saturdays.'],
    [[['Je', 'I'], ['n’ai', 'have'], ['jamais', 'never'], ['vu', 'seen'], ['la', 'the'], ['mer.', 'sea']], 'I’ve never seen the sea.'],
    [[['Tu', 'you'], ['as', 'have'], ['faim', 'hunger'], ['?', ''], ['Il', 'it'], ['reste', 'remains'], ['de', 'of'], ['la', 'the'], ['soupe.', 'soup']], 'Are you hungry? There’s some soup left.'],
    [[['On', 'we'], ['se', 'each-other'], ['retrouve', 'meet'], ['demain', 'tomorrow'], ['devant', 'in-front-of'], ['la', 'the'], ['gare', 'station'], ['?', '']], 'Shall we meet outside the station tomorrow?'],
  ];
  const PAL = ['#7D91E4', '#D78205', '#00B1F9', '#FE632A', '#B975FF', '#1DAD00', '#FF4BC1', '#55FF00'];
  const DUR = 6200; // one cue on screen, matching the timecodes below
  const pad = (v) => String(v).padStart(2, '0');
  const time = (ms) => `${Math.floor(ms / 3600000)}:${pad(Math.floor(ms / 60000) % 60)}:${pad(Math.floor(ms / 1000) % 60)}.${pad(Math.floor(ms % 1000 / 10))}`;
  const start = (n) => 1200 + n * 7000;
  const bgr = (hex) => `&H${hex.slice(5, 7)}${hex.slice(3, 5)}${hex.slice(1, 3)}&`;
  const french = (units) => units.map((u) => u[0]).join(' ').replace(/ ([?!])/g, ' $1');
  const isMark = (w) => /^[?!:;]$/.test(w);

  // The Dialogue event Parlarr's inline layout writes with the default style
  // (backend/parlarr/renderer/inline.py): [class, text, colour index] runs.
  function ass(n) {
    const [units, tr] = LINES[n];
    const runs = [['', `Dialogue: 0,${time(start(n))},${time(start(n) + DUR)},Learn,,0,0,0,,`]];
    const words = (list) => list.forEach(([text, k], j) => {
      runs.push(['a-tag', `{\\c${bgr(PAL[k % 8])}}`, k % 8], ['a-w', text + (j < list.length - 1 ? ' ' : ''), k % 8]);
    });
    words(units.map((u, k) => [u[0], k]));
    runs.push(['a-nl', '\\N'], ['a-tag', '{\\fs42\\i1\\b0}']);
    words(units.map((u, k) => [u[1], k]).filter((g) => g[0]));
    runs.push(['a-tag', '{\\i0\\b1\\fs58}'], ['a-nl', '\\N'], ['a-tag', '{\\c&HFFFFFF&\\fs46\\b0}'], ['', tr]);
    return runs;
  }

  const screen = document.getElementById('screen');
  if (screen) {
    const live = screen.querySelector('.sub');
    const said = document.getElementById('said');
    const code = document.getElementById('ass-code');
    const tc = document.getElementById('tc');
    const bar = screen.querySelector('.bar');
    const radios = screen.querySelectorAll('input[name="layout"]');
    let n = 0, paused = still.matches;

    const svg = (d) => {
      const ns = 'http://www.w3.org/2000/svg', s = document.createElementNS(ns, 'svg'), p = document.createElementNS(ns, 'path');
      s.setAttribute('viewBox', '0 0 16 16'); s.setAttribute('aria-hidden', 'true'); s.setAttribute('focusable', 'false');
      p.setAttribute('d', d); s.append(p);
      return s;
    };
    const ICON = { prev: 'M3 3h2v10H3zM13 3v10L6 8z', next: 'M11 3h2v10h-2zM3 3v10l7-5z', pause: 'M4 3h3v10H4zm5 0h3v10H9z', play: 'M4.5 2.5v11L13.5 8z' };
    const button = (cls, label, icon) => {
      const b = el('button', 'tb ' + cls); b.type = 'button';
      b.setAttribute('aria-label', label); b.append(svg(ICON[icon]));
      return b;
    };
    const bPrev = button('tb-prev', 'Previous line', 'prev');
    const bPlay = button('tb-play', 'Pause the demo', 'pause');
    const bNext = button('tb-next', 'Next line', 'next');
    const count = el('span', 'count');
    const track = el('span', 'track');
    track.setAttribute('aria-hidden', 'true');
    const segs = LINES.map((_, i) => { const s = el('span', `seg c${i + 1}`); s.append(el('i', 'fill')); track.append(s); return s; });
    const fish = el('img', 'fish');
    fish.loading = 'lazy'; fish.src = '/img/parlarr-mark-small.svg'; fish.alt = ''; fish.width = 22; fish.height = 22;
    const ctl = el('div', 'ctl');
    ctl.append(bPrev, bPlay, bNext, count);
    bar.prepend(ctl, track);
    track.style.setProperty('--dur', DUR + 'ms');

    function render(animate) {
      const [units, tr] = LINES[n];
      const src = el('p', 'sub-src');
      src.lang = 'fr';
      let host = src;
      units.forEach(([w, g], k) => {
        const u = el('span', `u c${k % 8 + 1}`);
        u.style.setProperty('--k', k);
        u.append(el('span', 'w', w));
        if (g) u.append(el('span', 'g', g));
        if (isMark(w) && host.lastChild) {
          // French puts a no-break space before "?": keep the mark with the word before it.
          const prev = host.lastChild, nb = el('span', 'nb');
          prev.replaceWith(nb); nb.append(prev, u);
        } else host.append(u);
      });
      live.replaceChildren(src, el('p', 'sub-tr', tr));
      live.classList.remove('enter');
      if (animate && !still.matches) { void live.offsetWidth; live.classList.add('enter'); }

      const fr = el('span', null, french(units)); fr.lang = 'fr';
      said.replaceChildren('French: ', fr, ` Word for word: ${units.map((u) => u[1]).filter(Boolean).join(', ')}. Translation: ${tr}`);
      code.replaceChildren(...ass(n).map(([cls, text, k]) => {
        if (!cls) return text;
        const s = el('span', k == null ? cls : `${cls} c${k + 1}`, text);
        return s;
      }));
      tc.textContent = `${time(start(n))} → ${time(start(n) + DUR)}`;
      count.textContent = `Line ${n + 1} of ${LINES.length}`;
      segs.forEach((s, i) => { s.classList.toggle('done', i < n); s.classList.remove('now'); });
      void track.offsetWidth; // restart the fill of the current line
      segs[n].classList.add('now');
      segs[n].append(fish);
    }

    const go = (d) => { n = (n + d + LINES.length) % LINES.length; render(true); };
    const setPaused = (v) => {
      paused = v;
      screen.classList.toggle('is-paused', v);
      bPlay.replaceChildren(svg(ICON[v ? 'play' : 'pause']));
      bPlay.setAttribute('aria-label', v ? 'Play the demo' : 'Pause the demo');
    };
    // The fill of the current segment is the clock: when it ends, the next line comes up.
    track.addEventListener('animationend', (e) => { if (e.animationName === 'fill' && !paused) go(1); });
    // Lines a visitor asks for are announced; lines that come up by themselves are not.
    const step = (d) => { go(d); say.replaceChildren(...[...said.childNodes].map((x) => x.cloneNode(true))); };
    bPrev.addEventListener('click', () => step(-1));
    bNext.addEventListener('click', () => step(1));
    bPlay.addEventListener('click', () => setPaused(!paused));

    // Pointing at a word lights it and its meaning, and the line waits while you read.
    live.addEventListener('pointerover', (e) => {
      const u = e.target.closest('.u');
      live.querySelectorAll('.hl').forEach((x) => x.classList.remove('hl'));
      if (u) u.classList.add('hl');
      screen.classList.toggle('is-held', !!u);
    });
    live.addEventListener('pointerleave', () => {
      live.querySelectorAll('.hl').forEach((x) => x.classList.remove('hl'));
      screen.classList.remove('is-held');
    });

    // Layout switch: without JS the radios set the layout through CSS :has(). With JS the layout
    // follows data-layout, so every word and gloss can glide from its old place to the new one.
    const layout = () => screen.querySelector('input[name="layout"]:checked').value;
    screen.dataset.layout = layout();
    radios.forEach((r) => r.addEventListener('change', () => {
      const items = [...live.querySelectorAll('.w, .g')];
      const before = items.map((x) => x.getBoundingClientRect());
      screen.dataset.layout = layout();
      if (still.matches) return;
      items.forEach((x, k) => {
        const a = before[k], b = x.getBoundingClientRect();
        x.style.transition = 'none';
        x.style.transform = `translate(${a.left - b.left}px, ${a.top - b.top}px)`;
      });
      void live.offsetWidth;
      items.forEach((x, k) => {
        x.style.transition = `transform 650ms cubic-bezier(.2, .8, .2, 1) ${k * 12}ms`;
        x.style.transform = '';
      });
    }));

    new IntersectionObserver(([e]) => screen.classList.toggle('is-off', !e.isIntersecting)).observe(screen);
    still.addEventListener('change', () => setPaused(still.matches));
    setPaused(paused);
    render(false);
  }

  // ---------------------------------------------------------------- screens: tabs
  // Without JS: a list of links and every screenshot. With JS: one tab stop, arrow keys.
  const shots = document.querySelector('[data-tabs]');
  if (shots) {
    const list = shots.querySelector('.tabs');
    const tabs = [...list.querySelectorAll('a')];
    const panels = tabs.map((a) => document.getElementById(a.hash.slice(1)));
    list.setAttribute('role', 'tablist');
    list.setAttribute('aria-labelledby', 'shots-h');
    list.querySelectorAll('li').forEach((li) => li.setAttribute('role', 'presentation'));
    const select = (k, focus) => {
      tabs.forEach((a, j) => {
        a.setAttribute('aria-selected', String(j === k));
        a.tabIndex = j === k ? 0 : -1;
        panels[j].hidden = j !== k;
      });
      if (focus) tabs[k].focus();
    };
    tabs.forEach((a, k) => {
      a.setAttribute('role', 'tab');
      a.setAttribute('aria-controls', panels[k].id);
      panels[k].setAttribute('role', 'tabpanel');
      panels[k].setAttribute('aria-labelledby', a.id);
      panels[k].tabIndex = 0;
      a.addEventListener('click', (e) => { e.preventDefault(); select(k, false); });
      a.addEventListener('keydown', (e) => {
        if (e.key === ' ') { e.preventDefault(); select(k, false); return; }
        const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
        const to = e.key === 'Home' ? 0 : e.key === 'End' ? tabs.length - 1 : step == null ? null : (k + step + tabs.length) % tabs.length;
        if (to == null) return;
        e.preventDefault();
        select(to, true);
      });
    });
    shots.classList.add('is-tabs');
    select(0, false);
  }

  // ---------------------------------------------------------------- copy buttons
  document.querySelectorAll('[data-copy]').forEach((box) => {
    const what = box.dataset.copy, src = box.querySelector('code');
    if (!navigator.clipboard || !src) return;
    // The visible label stays the start of the accessible name ("Copy compose.yaml"), also
    // while it reads "Copied" (WCAG 2.5.3).
    const b = el('button', 'copy'); b.type = 'button';
    const label = el('span', null, 'Copy');
    b.append(label, el('span', 'sr-only', ` ${what}`));
    let t = 0;
    b.addEventListener('click', async () => {
      let ok = true;
      try { await navigator.clipboard.writeText(src.textContent.trim() + '\n'); } catch { ok = false; }
      label.textContent = ok ? 'Copied' : 'Select and copy';
      b.classList.toggle('is-done', ok);
      say.textContent = ok ? `${what} copied to the clipboard` : 'Copying failed. Select the text and copy it.';
      clearTimeout(t);
      t = setTimeout(() => { label.textContent = 'Copy'; b.classList.remove('is-done'); say.textContent = ''; }, 2400);
    });
    box.querySelector('.code-head').append(b);
  });
})();
