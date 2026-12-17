"""Bounded Word 97-2003 import. No model or desktop automation."""
import argparse, json, os, signal, struct, subprocess, tempfile, zipfile
from pathlib import Path

VERSION = 'legacy-docx-v1'
MAX_BYTES = 100 * 1024 * 1024

class ConversionError(Exception):
    pass

def inspect_doc(source):
    import olefile
    if not source.is_file() or not 1 <= source.stat().st_size <= MAX_BYTES:
        raise ConversionError('LEGACY_DOC_INVALID')
    try:
        with olefile.OleFileIO(str(source), raise_defects=olefile.DEFECT_INCORRECT) as ole:
            entries = ole.listdir(streams=True, storages=True)
            names = {p.casefold() for entry in entries for p in entry}
            if {'encryptedpackage', 'encryptioninfo'} & names:
                raise ConversionError('LEGACY_DOC_ENCRYPTED')
            if {'vba', 'macros', 'objectpool', 'activex'} & names:
                raise ConversionError('LEGACY_DOC_ACTIVE_CONTENT')
            if not ole.exists('WordDocument'):
                raise ConversionError('LEGACY_DOC_INVALID')
            with ole.openstream('WordDocument') as stream:
                header = stream.read(32)
            if len(header) < 32 or struct.unpack_from('<H', header)[0] != 0xA5EC:
                raise ConversionError('LEGACY_DOC_INVALID')
            if struct.unpack_from('<H', header, 10)[0] & 0x8100:
                raise ConversionError('LEGACY_DOC_ENCRYPTED')
    except ConversionError:
        raise
    except Exception as error:
        raise ConversionError('LEGACY_DOC_INVALID') from error

def limits():
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (2 * 1024**3, 2 * 1024**3))
    resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_BYTES, MAX_BYTES))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

def convert(source, destination, executable='libreoffice', timeout=90):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    inspect_doc(source)
    process = None
    # Keep temporary copies on the caller's disk spool, not the container's RAM /tmp.
    with tempfile.TemporaryDirectory(prefix='bb-legacy-word-', dir=source.parent) as name:
        root = Path(name)
        profile = root / 'profile'
        (profile / 'user').mkdir(parents=True)
        (profile / 'user' / 'registrymodifications.xcu').write_text(
            '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
            '<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>'
            '<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>2</value></prop><prop oor:name="Field" oor:op="fuse"><value>false</value></prop></item>'
            '</oor:items>', encoding='utf-8')
        out = root / 'output'
        out.mkdir()
        # Fixed source basename: no user-controlled command options or output paths.
        local = root / 'source.doc'
        with source.open('rb') as src, local.open('xb') as dst:
            import shutil
            shutil.copyfileobj(src, dst)
        environment = {k: os.environ[k] for k in ['PATH', 'LANG', 'LC_ALL', 'LD_LIBRARY_PATH'] if k in os.environ}
        environment.update(HOME=str(root), TMPDIR=str(root), XDG_CACHE_HOME=str(root / 'cache'), SAL_USE_VCLPLUGIN='svp')
        try:
            process = subprocess.Popen([executable, '-env:UserInstallation=' + profile.as_uri(), '--headless', '--nologo', '--nodefault', '--norestore', '--nolockcheck', '--infilter=MS Word 97', '--convert-to', 'docx:Office Open XML Text', '--outdir', str(out), str(local)],
                env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True, preexec_fn=limits)
            def stop(signum, frame):
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
                raise ConversionError('LEGACY_DOC_INTERRUPTED')
            previous = signal.signal(signal.SIGTERM, stop)
            try:
                code = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired as error:
                raise ConversionError('LEGACY_DOC_TIMEOUT') from error
            finally:
                signal.signal(signal.SIGTERM, previous)
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
            result = out / 'source.docx'
            if code != 0 or not result.is_file() or not 1 <= result.stat().st_size <= MAX_BYTES:
                raise ConversionError('LEGACY_DOC_CONVERSION_FAILED')
            with zipfile.ZipFile(result) as package:
                if 'word/document.xml' not in package.namelist() or '[Content_Types].xml' not in package.namelist():
                    raise ConversionError('LEGACY_DOC_CONVERSION_FAILED')
                if sum(i.file_size for i in package.infolist()) > 300 * 1024 * 1024:
                    raise ConversionError('LEGACY_DOC_OUTPUT_LIMIT')
            import shutil
            with result.open('rb') as src, destination.open('xb') as dst:
                shutil.copyfileobj(src, dst)
        except FileNotFoundError as error:
            raise ConversionError('LEGACY_DOC_CONVERTER_UNAVAILABLE') from error
    return {'version': VERSION}

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('source')
    parser.add_argument('destination')
    args = parser.parse_args()
    try:
        print(json.dumps(convert(args.source, args.destination)))
    except Exception as error:
        code = str(error) if isinstance(error, ConversionError) else 'LEGACY_DOC_CONVERSION_FAILED'
        print(json.dumps({'error': code}))
        raise SystemExit(1)
