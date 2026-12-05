# Cookbook — 12 Recipes

1. **30s short**: `daddykaido make voice.mp3 --format short --quality balanced`
2. **History explainer**: `--niche history --style history-sepia`
3. **Using a script**: `--script script.txt` (overrides STT)
4. **Privacy mode**: `--privacy` (no cloud STT/vision)
5. **Fix a bad shot**: `daddykaido qa inspect` then swap asset in Studio
6. **Locking**: `daddykaido qa lock <proj> shot_003`
7. **Variants**: `daddykaido make voice.mp3 --variants 2 --quality best`
8. **Adding music packs**: place packs in `workspace/audio_pack/`
9. **Adding a source plugin**: `daddykaido plugin new source my_source --out ./plugins_builtin`
10. **Batch mode**: `daddykaido make-batch ./voices --quality draft`
11. **Debug with debug-bundle**: `daddykaido debug-bundle --out bundle.txt`
12. **Adding a channel**: `daddykaido channel new my_channel --niche finance --language hinglish`
