# PyInstaller spec recipe — never bundle FFmpeg (explain why)
# FFmpeg is system-dependent, GPL-sensitive, and large; users install separately per docs.
# Use: pyinstaller pyinstaller.spec
block_cipher = None
a = Analysis(['src/daddykaido/cli.py'], pathex=['src'])
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(pyz, a.scripts, name='daddykaido', console=True)
