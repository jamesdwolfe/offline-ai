from pathlib import Path
import os
from PyInstaller.utils.hooks import collect_all

project = Path(SPECPATH).parent
pdf_data, pdf_binaries, pdf_imports = collect_all("pypdfium2")
raw_data, raw_binaries, raw_imports = collect_all("pypdfium2_raw")
xls_data, xls_binaries, xls_imports = collect_all("xlrd")
analysis = Analysis(
    [str(project / "app.py")],
    pathex=[str(project)],
    datas=[(str(project / "web" / name), "web") for name in ("index.html", "style.css", "app.js", "features.js", "projects.js")]
          + pdf_data + raw_data + xls_data,
    binaries=pdf_binaries + raw_binaries + xls_binaries,
    hiddenimports=pdf_imports + raw_imports + xls_imports,
)
archive = PYZ(analysis.pure)
executable = EXE(
    archive,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="offline-ai-server",
    console=True,
    target_arch="arm64",
    codesign_identity=os.environ.get("OFFLINE_AI_SIGN_IDENTITY", "-"),
)
collection = COLLECT(executable, analysis.binaries, analysis.datas, name="offline-ai-server")
bundle = BUNDLE(
    collection,
    name="OfflineAIServer.app",
    bundle_identifier="local.offline-ai.backend",
    info_plist={"LSBackgroundOnly": True},
)
