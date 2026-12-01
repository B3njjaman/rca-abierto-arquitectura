"""Arma la carpeta portable de Windows x64 (Python embebido + dependencias + rca-abierto).

Uso:  python herramientas/construir_portable.py --destino <carpeta>

Parte del contenido commiteado (git archive HEAD). No instala nada en el sistema, no pide
administrador y no toca ninguna politica de TI: solo descarga de python.org y PyPI.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from email.parser import Parser
from pathlib import Path

PY_VERSION = "3.12.10"
PY_URL = f"https://www.python.org/ftp/python/{PY_VERSION}/python-{PY_VERSION}-embed-amd64.zip"
# SHA-256 publicado por python.org en el SBOM oficial (PY_URL + ".spdx.json", paquete "cpython").
PY_SHA256 = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"
# PyMuPDF se compila con MSVC 14.44 y pide esta DLL, que un Windows recien instalado no trae.
# Va sin modificar junto a python.exe; la version tiene que ser igual o posterior a la del compilador.
VC_PAQUETE = "msvc-runtime==14.51.36231"
VC_SHA256 = "89f70d1a37bb64164cdb09d02dd82d6b1400e1310be2995b4ed5a9f23efe2222"
VC_DLL = ("msvcp140.dll",)
# PyMuPDF 2.0 trae adentro pymupdf.layout y pymupdf4llm. La lectura no los usa (da lo mismo sin ellos), necesitan
# numpy y onnxruntime, y el codigo fuente publicado en PyPI no trae layout: se sacan y LICENCIAS_TERCEROS.txt lo dice.
QUITAR = ("pymupdf/layout", "pymupdf4llm", "bin")
ESPERADOS = {"pymupdf", "fitz", "openpyxl", "et_xmlfile", "rca_abierto"}
NOMBRE = "rca-abierto-portable"
ZIP_NOMBRE = "rca-abierto-portable-win64.zip"
RAIZ = Path(__file__).resolve().parent.parent
SIN_DECLARAR = "No declarada en los metadatos"


def fallar(msg: str) -> None:
    sys.exit(f"ERROR: {msg}")


def correr(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, text=True, capture_output=True, **kw)
    if r.returncode:
        fallar(f"{' '.join(map(str, cmd))}\n{r.stdout}\n{r.stderr}")
    return r


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def comprobar_entorno() -> None:
    if sys.version_info[:2] != (3, 12) or sys.maxsize <= 2**32 or sys.platform != "win32":
        fallar("se necesita Python 3.12 x64 en Windows para construir")
    r = correr(["git", "-C", str(RAIZ), "status", "--porcelain", "--untracked-files=no"])
    if r.stdout.strip():
        fallar("hay cambios sin commitear en archivos versionados:\n" + r.stdout)


def exportar_commit(dest: Path) -> None:
    """Extrae HEAD a dest: nada de archivos ignorados ni de la carpeta de trabajo."""
    tar = dest.parent / "head.tar"
    correr(["git", "-C", str(RAIZ), "archive", "--format=tar", "-o", str(tar), "HEAD"])
    dest.mkdir()
    with tarfile.open(tar) as t:
        t.extractall(dest, filter="data")
    tar.unlink()


def descargar_python(cache: Path) -> Path:
    z = cache / PY_URL.rsplit("/", 1)[1]
    if not z.exists():
        print(f"Descargando {PY_URL}")
        urllib.request.urlretrieve(PY_URL, z)
    h = sha256(z)
    if h != PY_SHA256:
        z.unlink()
        fallar(f"SHA-256 de {z.name} no coincide: {h} != {PY_SHA256}")
    print(f"SHA-256 del embeddable correcto: {h}")
    return z


def comprobar_firma(exe: Path, firmante: str) -> None:
    ruta = str(exe).replace("'", "''")
    ps = (f"$s = Get-AuthenticodeSignature -LiteralPath '{ruta}'; "
          "'{0}|{1}' -f $s.Status, $s.SignerCertificate.Subject")
    r = correr(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps])
    estado, _, sujeto = r.stdout.strip().partition("|")
    print(f"Firma de {exe.name}: {estado} | {sujeto}")
    if estado != "Valid" or firmante not in sujeto:
        fallar(f"{exe.name} no tiene firma valida de {firmante}")


def preparar_python(zip_py: Path, py_dir: Path) -> None:
    with zipfile.ZipFile(zip_py) as z:
        z.extractall(py_dir)
    comprobar_firma(py_dir / "python.exe", "Python Software Foundation")
    pth = py_dir / "python312._pth"
    pth.write_text("python312.zip\n.\nLib\\site-packages\n", encoding="ascii", newline="\r\n")
    # Sin "import site": el interprete queda aislado (sin site de usuario ni PYTHONPATH);
    # las dependencias se encuentran por la linea Lib\site-packages.
    (py_dir / "Lib" / "site-packages").mkdir(parents=True)


def instalar(src: Path, py_dir: Path, trabajo: Path) -> None:
    sp = py_dir / "Lib" / "site-packages"
    pip = [sys.executable, "-m", "pip", "--disable-pip-version-check", "--no-input"]
    req = src / "requisitos.txt"
    print("Instalando requisitos.txt sin dependencias adicionales")
    correr(pip + ["install", "--target", str(sp), "--only-binary=:all:", "--platform", "win_amd64",
                  "--python-version", "3.12", "--implementation", "cp", "--no-compile", "--no-deps",
                  "--upgrade", "-r", str(req)])
    for carpeta in QUITAR:
        shutil.rmtree(sp / carpeta, ignore_errors=True)
    ruedas = trabajo / "ruedas"
    print("Construyendo la rueda del proyecto")
    correr(pip + ["wheel", "--no-deps", "-w", str(ruedas), str(src)])
    rueda = next(ruedas.glob("*.whl"))
    correr(pip + ["install", "--target", str(sp), "--no-deps", "--no-compile", "--upgrade", str(rueda)])
    shutil.rmtree(sp / "bin", ignore_errors=True)
    sobran = sorted(p.name for p in sp.iterdir() if p.name not in ESPERADOS and not p.name.endswith(".dist-info"))
    if sobran or any((sp / carpeta).exists() for carpeta in QUITAR):
        fallar("hay paquetes que no deberian ir: " + ", ".join(sobran or QUITAR))


def agregar_vc(py_dir: Path, trabajo: Path) -> None:
    """Copia las DLL de Visual C++ sin modificarlas, con el hash del paquete y la firma de Microsoft comprobados."""
    carpeta = trabajo / "vc"
    carpeta.mkdir()
    req = trabajo / "vc.txt"
    req.write_text(f"{VC_PAQUETE} --hash=sha256:{VC_SHA256}\n", encoding="utf-8")
    correr([sys.executable, "-m", "pip", "--disable-pip-version-check", "--no-input", "download", "--no-deps",
            "--only-binary=:all:", "--platform", "win_amd64", "--python-version", "3.12", "--implementation", "cp",
            "--require-hashes", "-d", str(carpeta), "-r", str(req)])
    with zipfile.ZipFile(next(carpeta.glob("*.whl"))) as z:
        for nombre in VC_DLL:
            entrada = next((n for n in z.namelist() if n.endswith(f".data/data/{nombre}")), None)
            if entrada is None:
                fallar(f"el paquete de Visual C++ no trae {nombre}")
            (py_dir / nombre).write_bytes(z.read(entrada))
            comprobar_firma(py_dir / nombre, "Microsoft")


def limpiar(py_dir: Path) -> None:
    sp = py_dir / "Lib" / "site-packages"
    shutil.rmtree(sp / "bin", ignore_errors=True)
    for p in py_dir.rglob("direct_url.json"):
        p.unlink()
    for p in sorted(py_dir.rglob("__pycache__"), reverse=True):
        shutil.rmtree(p, ignore_errors=True)
    for p in sp.glob("*.dist-info"):
        for extra in ("INSTALLER", "REQUESTED"):
            (p / extra).unlink(missing_ok=True)
    # RECORD sin lineas de los archivos borrados
    for rec in sp.glob("*.dist-info/RECORD"):
        lineas = [l for l in rec.read_text(encoding="utf-8").splitlines()
                  if "direct_url.json" not in l and not l.startswith(("..\\bin", "../bin", "bin\\", "bin/"))
                  and "INSTALLER" not in l and "REQUESTED" not in l
                  and not l.startswith(("pymupdf/layout/", "pymupdf4llm/"))]
        rec.write_text("\n".join(lineas) + "\n", encoding="utf-8")


def licencias(py_dir: Path, salida: Path) -> list[tuple[str, str, str, str]]:
    sp = py_dir / "Lib" / "site-packages"
    filas, bloques = [], []
    for di in sorted(sp.glob("*.dist-info"), key=lambda p: p.name.lower()):
        meta = Parser().parsestr((di / "METADATA").read_text(encoding="utf-8", errors="replace"))
        nombre, version = meta.get("Name", di.name), meta.get("Version", "?")
        lic = meta.get("License-Expression") or (meta.get("License") or "").strip()
        if lic.upper() == "UNKNOWN":
            lic = ""
        if not lic:
            clas = [c.split("::", 1)[-1].strip() for c in meta.get_all("Classifier", []) if c.startswith("License ::")]
            lic = "; ".join(clas) + " (clasificador)" if clas else ""
        if "\n" in lic or len(lic) > 120:
            lic = "Texto completo en el archivo de licencia incluido"
        if not lic:
            lic = SIN_DECLARAR
        url = meta.get("Home-page") or ""
        if not url:
            for pu in meta.get_all("Project-URL", []):
                url = pu.split(",", 1)[-1].strip()
                if url:
                    break
        url = url or "No declarada en los metadatos"
        textos = sorted(p for p in di.rglob("*") if p.is_file() and re.search(
            r"(licen[sc]e|copying|notice|authors)", p.name, re.I) and p.suffix.lower() in ("", ".txt", ".md", ".rst"))
        filas.append((nombre, version, lic, url))
        b = [f"{'=' * 78}\n{nombre} {version}\nLicencia declarada: {lic}\nURL: {url}"]
        if textos:
            for t in textos:
                b.append(f"\n--- {t.relative_to(sp).as_posix()} ---\n" +
                         t.read_text(encoding="utf-8", errors="replace").strip())
        else:
            b.append("\n(El paquete no incluye un archivo de licencia en su dist-info.)")
        bloques.append("\n".join(b))
    lic_py = py_dir / "LICENSE.txt"
    cab = (f"LICENCIAS DE TERCEROS\n\nGenerado desde los metadatos de los paquetes instalados. Donde dice\n"
           f"\"{SIN_DECLARAR}\" el paquete no declara licencia: no se inventa ninguna.\n\n"
           f"{'=' * 78}\nPython {PY_VERSION} (embeddable package)\nLicencia: Python Software Foundation License\n"
           f"URL: https://www.python.org/\nTexto: python\\LICENSE.txt\n"
           f"{lic_py.read_text(encoding='utf-8', errors='replace').strip() if lic_py.exists() else ''}\n")
    cab += (f"\n{'=' * 78}\nMicrosoft Visual C++ Runtime ({', '.join(VC_DLL)}, desde {VC_PAQUETE})\n"
            "Archivos de Microsoft, sin modificar y con su firma. Se distribuyen segun los terminos de\n"
            "'Distributable Code' de Visual Studio 2022:\n"
            "https://learn.microsoft.com/visualstudio/releases/2022/redistribution\n"
            f"\n{'=' * 78}\nCodigo fuente de los componentes AGPL\n"
            "Este paquete completo se distribuye bajo AGPL-3.0 (texto en LICENCIA_AGPL-3.0.txt), porque incluye\n"
            "PyMuPDF 2.0 y MuPDF 1.28.5. Modificacion: se quitaron las carpetas pymupdf/layout y pymupdf4llm,\n"
            "que este programa no usa; el resto va igual. Su codigo fuente esta en:\n"
            "https://pypi.org/project/pymupdf/2.0/#files (pymupdf-2.0.tar.gz)\n"
            "https://github.com/pymupdf/PyMuPDF/tree/2.0\n"
            "https://mupdf.com/releases (MuPDF 1.28.5)\n"
            "El codigo de rca-abierto (MIT) va en src. Con el script que arma este paquete, esta en\n"
            "https://github.com/B3njjaman/rca-abierto-arquitectura\n")
    salida.write_text(cab + "\n" + "\n\n".join(bloques) + "\n", encoding="utf-8", newline="\n")
    return filas


def buscar_rastros(carpeta: Path, rutas: list[str]) -> list[str]:
    """Busca rutas/usuario del PC de construccion en archivos, binarios y dentro de .zip/.whl."""
    pats = []
    for r in rutas:
        for variante in {r, r.replace("\\", "/")}:
            pats.append(re.compile(re.escape(variante.encode("utf-8")), re.I))
            pats.append(re.compile(re.escape(variante.encode("utf-16-le")), re.I))
    user = getpass.getuser().encode()
    # usuario como palabra aislada (evita "Benjamin" del autor del proyecto)
    pats.append(re.compile(rb"(?<![A-Za-z0-9\xc3])" + re.escape(user) + rb"(?![A-Za-z0-9\xc3])", re.I))
    # Cualquier C:\Users\<otro>, salvo lo de terceros: rutas del CI de numpy ("runneradmin", en
    # __config__.py y DELVEWHEEL) y el ejemplo "Barney" de un docstring de CPython.
    pats.append(re.compile(rb"[A-Z]:[\\/]+Users[\\/]+(?![\\/]*(?:runneradmin|Barney))", re.I))
    pats.append(re.compile("C:\\Users\\".encode("utf-16-le"), re.I))
    hallazgos = []

    def revisar(nombre: str, datos: bytes) -> None:
        for pt in pats:
            if pt.search(datos):
                hallazgos.append(f"{nombre}: {pt.pattern[:70]!r}")
                return

    for p in carpeta.rglob("*"):
        if not p.is_file():
            continue
        revisar(str(p.relative_to(carpeta)), p.read_bytes())
        if p.suffix.lower() in (".zip", ".whl"):
            with zipfile.ZipFile(p) as z:
                for n in z.namelist():
                    revisar(f"{p.relative_to(carpeta)}!{n}", z.read(n))
    return hallazgos


def crear_zip(carpeta: Path, destino_zip: Path) -> None:
    with zipfile.ZipFile(destino_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in sorted(carpeta.rglob("*")):
            if p.is_file():
                z.write(p, Path(carpeta.name, p.relative_to(carpeta)).as_posix())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--destino", required=True, type=Path, help="carpeta donde queda rca-abierto-portable y el ZIP")
    destino = ap.parse_args().destino.resolve()
    t0 = time.time()
    comprobar_entorno()
    destino.mkdir(parents=True, exist_ok=True)
    final = destino / NOMBRE
    if final.exists():
        fallar(f"{final} ya existe; borrala o elige otro destino")
    zip_final = destino / ZIP_NOMBRE
    trabajo = Path(tempfile.mkdtemp(prefix="rca_build_", dir=destino))
    try:
        src = trabajo / "src_commit"
        exportar_commit(src)
        zip_py = descargar_python(trabajo)
        py_dir = final / "python"
        preparar_python(zip_py, py_dir)
        instalar(src, py_dir, trabajo)
        agregar_vc(py_dir, trabajo)
        limpiar(py_dir)
        for nombre in ("README.md", "LICENSE", "rca.bat", "iniciar.bat", "pyproject.toml", "requisitos.txt"):
            shutil.copy2(src / nombre, final / nombre)
        shutil.copy2(src / "herramientas" / "agpl-3.0.txt", final / "LICENCIA_AGPL-3.0.txt")
        shutil.copytree(src / "ejemplos", final / "ejemplos")
        shutil.copytree(src / "src", final / "src")
        filas = licencias(py_dir, final / "LICENCIAS_TERCEROS.txt")
        rastros = buscar_rastros(final, [str(trabajo), str(RAIZ), str(destino), str(Path.home())])
        if rastros:
            fallar("quedaron rastros del PC de construccion:\n  " + "\n  ".join(rastros))
        crear_zip(final, zip_final)
        (destino / (ZIP_NOMBRE + ".sha256")).write_text(f"{sha256(zip_final)} *{ZIP_NOMBRE}\n", encoding="ascii")
    finally:
        shutil.rmtree(trabajo, ignore_errors=True)
    print("\nLicencias:")
    for f in filas:
        print("  " + " | ".join(f))
    print(f"\nZIP: {zip_final} ({zip_final.stat().st_size / 1e6:.1f} MB)")
    print(f"SHA-256 del ZIP: {sha256(zip_final)}")
    print(f"Tiempo: {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
