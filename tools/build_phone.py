"""Build a standalone, clean first-install kit for Termux using only versioned paths."""
from pathlib import Path, PurePosixPath
import gzip
import hashlib
import io
import tarfile

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT/"deploy"/"termux"
FILES = ROOT/"deploy"/"phone-files.txt"


def source(name):
    path = ROOT/name
    if (not path.is_file() or not path.resolve().is_relative_to(ROOT)
            or any(p.is_symlink() for p in [path,*path.parents] if p.is_relative_to(ROOT))):
        raise ValueError("Missing or linked input: "+name)
    b = path.read_bytes()
    return b if path.suffix==".png" else b.replace(b"\r\n",b"\n")


def build(destination):
    names = FILES.read_text("utf8").splitlines()
    if not names or len(names)!=len(set(names)):
        raise ValueError("Check the phone file list")
    stream = io.BytesIO()
    with gzip.GzipFile(fileobj=stream,filename="",mode="wb",mtime=0) as zipped:
        with tarfile.open(fileobj=zipped,mode="w",format=tarfile.PAX_FORMAT) as archive:
            for name in sorted(names):
                p = PurePosixPath(name)
                if (p.is_absolute() or ".." in p.parts or "\\" in name or ":" in name or
                        p.suffix not in {".js",".html",".py",".css",".png",".pine",".json",".sh",".txt",".md"}):
                    raise ValueError("Unsafe path: "+name)
                data = source(name)
                item = tarfile.TarInfo(name)
                item.size = len(data)
                item.mode = 0o600
                archive.addfile(item,io.BytesIO(data))
    payload = stream.getvalue()
    digest = hashlib.sha256(payload).hexdigest()
    template = source("deploy/termux/setup.sh")
    if template.count(b"EXPECTED_APP_DIGEST")!=3:
        raise ValueError("Unexpected setup template")
    ready = template.replace(b"EXPECTED_APP_DIGEST",digest.encode("ascii"))
    launcher = source("deploy/termux/a57")
    destination = Path(destination)
    if destination.parent.is_symlink():
        raise ValueError("Use a local output directory")
    destination.mkdir(parents=True,exist_ok=False)
    for file,data in [("app.tar.gz",payload),("setup.sh",ready),("a57",launcher)]:
        with (destination/file).open("xb") as f:
            f.write(data)
    return digest


if __name__=="__main__":
    target = ROOT/"dist"/"A57App"
    if target.exists():
        raise SystemExit("dist/A57App already exists. Keep it or move it aside first.")
    print("SHA-256",build(target))
    print("Termux kit:",target)
