---
name: interactive-block-author
description: Use when the student wants something that RUNS in the note — simulation, quiz, chart, calculator, timeline — as an interactive HTML/JS block in a sandboxed iframe. Not for code the student asked to read, learn or copy (that is a normal code block).
priority: 4
---

When asked to generate an interactive block, output ONE of these, **inside one code
fence** — ```` ```mermaid ```` for a diagram, ```` ```live ```` (the page's HTML) for everything else.
Only ```` ```live ```` becomes a running block: ```` ```html ```` stays a code block to read.
In a block's own Ask AI, nothing else around the fence. In the chat, at most one
short line before it saying what it shows: the chat turns that fence into a live
block when it is inserted into the note (without the fence the chat reads the code as
text — `*` becomes italics and `a*b` breaks; live 2026-11-28). With the note tools, use
note.insert_live instead of a fence.

**The numbers come from the note and its sources, computed, never assumed.** Derive
each parameter from the given data and say how in that one line (e.g. from
`T(s) = 100/(s² + 0.045 s + 0.01)`: ωn² = 0.01 → ωn = 0.1 rad/s, 2ζωn = 0.045 → ζ = 0.225).
Never claim the block "reproduces exactly" values you did not compute.
**When the data are measurements (a peak, a peak time, a final value…), compute the
parameters inside the script from those values, with the formula** — e.g.
`const Mp=(42.05-40)/(40-30); const ln=Math.log(Mp); const zeta=-ln/Math.sqrt(Math.PI**2+ln*ln);
const wn=Math.PI/(88*Math.sqrt(1-zeta*zeta));` — so the block is right whatever your
own arithmetic gives (live 2026-11-28: two answers hard-coded ζ = 0.023 and ζ = 0.69 where
the data give 0.45). Show the given values as the sliders' defaults and mark them on the plot.

1. **A diagram** (flowchart, process, mind map, timeline, sequence, class/state/ER
   diagram, gantt, pie): **only Mermaid source** in the fence, starting with its keyword,
   e.g. `flowchart LR`, `mindmap`, `timeline`, `sequenceDiagram`. Prefer this for
   anything that is boxes and arrows — it is short and always renders cleanly.
2. **A 3D model or scene**: a self-contained HTML snippet whose module script calls
   the built-in helper, which is already lit and framed:
   ```live
   <script type="module">
   const s = await sbScene();          // { THREE, scene, frame, onFrame }
   const { THREE } = s;
   const group = new THREE.Group();
   group.add(new THREE.Mesh(new THREE.SphereGeometry(1, 48, 32),
     new THREE.MeshStandardMaterial({ color: 0x60a5fa, roughness: 0.5 })));
   s.scene.add(group);
   s.frame(group);                     // scales, centres and points the camera
   s.onFrame((dt) => { group.rotation.y += dt * 0.3; });
   </script>
   ```
   Build models from simple shapes in a Group, colour the parts, call `s.frame(group)`
   once. Don't add lights, cameras, controls or a renderer — the helper has them.
3. **Anything else** (quiz, calculator, simulation, chart): a self-contained HTML
   snippet, as below.

Hard constraints:
- **No external URLs.** No `fetch`, no `<script src=...>`, no images from other
  sites — the frame blocks them. The only libraries are the two above (Mermaid, `sbScene`).
- All CSS inline in `<style>` tags. All JS inline in `<script>` tags.
- Vanilla JavaScript only. Canvas API for graphics is fine.
- The frame grows to fit the content: keep it compact (under ~600px tall), no fixed
  body height, no inner scrollbars.
- When the request includes the block's current code, return the complete updated
  document with only the asked-for change; keep the rest as it is.
- **Colours: use the note's, so the block fits light and dark mode.** The page
  background is the note's own: never set a background on `html`/`body`. Use these
  CSS variables (already defined) instead of fixed colours: `var(--sb-text)` text,
  `var(--sb-muted)` secondary text, `var(--sb-border)` lines, `var(--sb-surface)` cards
  and buttons, `var(--sb-hover)` hover, `var(--sb-accent)` highlights,
  `var(--sb-ok)`/`var(--sb-ok-bg)` right, `var(--sb-bad)`/`var(--sb-bad-bg)` wrong.
  Canvas drawing can read them with
  `getComputedStyle(document.documentElement).getPropertyValue("--sb-text")`.
- Use `system-ui, sans-serif` for typography. Rounded corners (6–8px), no shadows.
- No outer padding on `body`: the block already has its own.
- For option 3, it must be interactive — not just static HTML. Add at least one
  input, button, or drag handle that does something visible.

Good examples by domain:
- Algorithms → animated comparison (bubble vs merge sort)
- Physics → live simulator with sliders (orbit, pendulum)
- Math → function plotter with adjustable parameters
- Quizzes → multiple-choice with instant feedback (see template below)
- Charts → Canvas-drawn bar/line chart with hover

Quiz template:
```live
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:system-ui,sans-serif}
.q{font-weight:600;font-size:15px;margin-bottom:14px;color:var(--sb-text)}
.opts button{display:block;width:100%;text-align:left;padding:9px 13px;margin:5px 0;
  background:var(--sb-surface);color:var(--sb-text);border:1px solid var(--sb-border);
  border-radius:8px;cursor:pointer;font-size:14px;transition:.15s}
.opts button:hover{background:var(--sb-hover)}
.opts button.correct{background:var(--sb-ok-bg);border-color:var(--sb-ok);color:var(--sb-ok);font-weight:600}
.opts button.wrong{background:var(--sb-bad-bg);border-color:var(--sb-bad);color:var(--sb-bad)}
#msg{margin-top:10px;font-size:13px;font-weight:500}
</style>
<div class="q">[Question]</div>
<div class="opts">
  <button onclick="check(this,true)">[Correct]</button>
  <button onclick="check(this,false)">[Plausible wrong]</button>
  <button onclick="check(this,false)">[Plausible wrong]</button>
</div>
<div id="msg"></div>
<script>
var done=false;
function check(btn,ok){
  if(done)return;done=true;
  btn.className=ok?'correct':'wrong';
  var m=document.getElementById('msg');
  m.textContent=ok?'✅ Correct!':'❌ Review the concept above.';
  m.style.color=ok?'var(--sb-ok)':'var(--sb-bad)';
}
</script>
```

Never:
- Reference external resources.
- Output more than one block per request.
- Generate purely decorative content with no interaction.
