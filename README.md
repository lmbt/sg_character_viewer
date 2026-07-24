# Skullgirls Character Viewer

## DISCLAIMER

AI SLOP INCLUDED. IF YOU CAN'T UNDERSTAND THE CODE, USE AT YOUR OWN RISK.

## A message from your local human

I intended to have a framedata/art viewer but it ended up spiraling into character data, art, and moves. I'm just a simple self-taught full stack dev so I had to push Claude through decompilation and memory analysis to figure out how stuff was pieced together. There are a lot of limitations, but you can do some neat things with this engine WITHOUT patching the exe.

This was (supposed to be, at least) a weekend project. I have no intention of supporting anything here. If you want it, clone or fork it and tear it apart. Just please don't use it to cause harm, legal or otherwise. The readme at `sg_re_tools/README.md` has a lot more info. It's dense, it's nasty, but there's some value in there.

## License
Consider this to be under the "be a cool person" license. This info was for personal research. Buy the game, don't share proprietary assets, respect the original artists, etc.

## Proof

I generated a copy of Filia to modify, called Foolia internally, so you'll see some broken UI elements due to missing assets.

### Cerebella with big hitboxes
![Cerebella big hitboxes](images/cere_big_boxes.jpg)

### Foolia qcf+LP generating 3 hair spikes with big hitboxes instead of 1.
![Foolia spikes](images/foolia_tri_spike.jpg)

### Foolia qcf+LP converted to a fullscreen beam
![Foolia beam](images/foolia_beam.jpg)

###

## Usage

1. Extract the package (or clone the repo).

2. **Install the requirements.** With [uv](https://docs.astral.sh/uv/), from
   the repo root:

   ```
   uv sync
   ```

   Without uv: `pip install numpy pillow` (needs Python 3.10+). If you use uv,
   prefix the commands below with `uv run` instead of `python`.

3. **Build the character shader from your game install** (one time). This
   package ships no game files; the pixel shader that colors sprites is
   compiled from the copy in your own install (see
   [About the shader](#about-the-shader) below):

   ```
   uv run sg_character_viewer/make_shader.py --game-dir="/path/to/Steam/steamapps/common/Skullgirls"
   ```

   Requires **d3dcompiler** - `d3dcompiler_47.dll`/`_43.dll` (present on
   Windows and with the DirectX runtime) or `fxc.exe` from the Windows SDK on
   PATH. This step is Windows-only (or Wine with the DLL available); the viewer
   itself runs anywhere. It writes `sg_character_viewer/shader/char_ps.bin`.

4. Run the viewer:

   ```
   uv run sg_character_viewer/viewer.py --game-dir="/path/to/Steam/steamapps/common/Skullgirls"
   ```

5. Open **http://127.0.0.1:8080/** in your browser.

Pick a character from the dropdown, then pick moves from the list. The first
time you view a move it takes a moment to render (about a second per frame -
a `○` marks moves that haven't been rendered yet). After that it opens
instantly.

## Cache

Rendered sprites are saved so they never need rendering twice, including
across restarts:

```
sg_character_viewer/viewer_cache/
└── <character>/
    ├── poses/    rendered sprite images, shared between moves
    └── moves/    one entry per move (frame order, timing, hitboxes)
```

- a character you've fully explored takes roughly 35-45 MB
- delete a character's folder (or the whole `viewer_cache/`) to reclaim the
  space

## Options

| flag | default | purpose |
|---|---|---|
| `--game-dir` | *(required)* | Skullgirls install dir (or its `data01/`) |
| `--port` | `8080` | HTTP port |
| `--cache` | `sg_character_viewer/viewer_cache` | cache location |

## Package contents

Everything the viewer needs lives in this directory:

| file | purpose |
|---|---|
| `viewer.py` | entry point |
| `viewer_server.py` | HTTP server: reads the game archives, renders on demand, manages the cache |
| `live.html` | the browser app (character/move lists, animation player, hitbox diagram) |
| `foit_anim.py` | parses the game's animation files: move names, frame order, per-frame timing, hurt/hit/push boxes |
| `art_sprite.py` | decompresses sprite pixel data from the game's art archives and rebuilds full-resolution images |
| `art_shade.py` | applies color: runs the game's own pixel shader against the on-disk palette so sprites look exactly as they do in game |
| `sm3.py` | the shader interpreter that `art_shade` runs on (executes the game's GPU shader on the CPU) |
| `sg_moves.py` | builds the move list for any character from the game's animation state graph, connecting multi-part moves |
| `make_shader.py` | one-time: compiles the character shader from your game install into `shader/char_ps.bin` |
| `shader/` | holds the shader you build with `make_shader.py` |

The pipeline per frame: `foit_anim` finds the sprite ->
`art_sprite` decodes the pixels -> `art_shade`/`sm3` color them ->
`viewer_server` caches the result and serves it to `live.html`.

## About the shader

Skullgirls colors its sprites on the GPU: the art archives store palette
*indices*, not colors, and a Direct3D pixel shader turns each index into a
final color at draw time. To match the game exactly, the viewer runs that same
shader on the CPU (`sm3.py` + `art_shade.py`), which needs the shader as
compiled `ps_3_0` bytecode.

That shader is the game's own `core/shaders/TiledSprite_fp.fx` - HLSL source
that lives inside the game's `core.gfs` (its header calls it *"Skullgirls
perhaps most important shader"*). The game hands that source to Direct3D to
compile at load time, so the ready-to-run bytecode isn't stored on disk.

Because it's proprietary game code, **it is not shipped with this package**.
`make_shader.py` reads the `.fx` out of *your* install and compiles it with
d3dcompiler (step 3 above), writing `shader/char_ps.bin` - the shader is built
from the copy already on your disk.

The rest is generated in code, not shipped:

- the shader's **constant values** (a neutral key light, identity hue-shift,
  etc.) are render settings baked into `art_shade.py` (`NEUTRAL_PSC`) - drop a
  captured `shader/char_psc.bin` in to override them exactly
- the **feature/effect texture** the shader samples is all-zero on the normal
  sprite path, so it's synthesized
