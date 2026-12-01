"""Exercise pip from the installed runtime without network or system changes."""
import argparse
import csv
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

def run_checked(command, *, timeout):
    # GUI-subsystem executables need explicit standard handles, even for pip --version.
    result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=timeout)
    sys.stdout.buffer.write(result.stdout)
    sys.stdout.buffer.flush()
    result.check_returncode()


def check(interpreter):
    interpreter = Path(interpreter).resolve()
    run_checked([str(interpreter), '-I', '-m', 'pip', '--version'], timeout=60)
    with tempfile.TemporaryDirectory(prefix='formix-pip-check-') as temp:
        folder = Path(temp)
        wheel = folder / 'formix_ci_dependency-1.0-py3-none-any.whl'
        metadata = 'formix_ci_dependency-1.0.dist-info/'
        files = {'formix_ci_dependency.py': 'VALUE = "installed successfully"\n',
                 metadata + 'METADATA': 'Metadata-Version: 2.1\nName: formix-ci-dependency\nVersion: 1.0\n',
                 metadata + 'WHEEL': 'Wheel-Version: 1.0\nGenerator: Formix CI\nRoot-Is-Purelib: true\nTag: py3-none-any\n'}
        record = io.StringIO()
        writer = csv.writer(record)
        for name in [*files, metadata + 'RECORD']:
            writer.writerow([name, '', ''])
        files[metadata + 'RECORD'] = record.getvalue()
        with zipfile.ZipFile(wheel, 'w') as archive:
            for name, value in files.items():
                archive.writestr(name, value)
        target = folder / 'installed dependency'
        run_checked([str(interpreter), '-I', '-u', '-X', 'utf8', '-m', 'pip', '--isolated',
                        'install', '--no-index', '--no-deps', '--no-cache-dir', '--progress-bar', 'raw',
                        '--target', str(target), str(wheel)], timeout=120)
        run_checked([str(interpreter), '-I', '-c',
                        'import sys; sys.path.insert(0,sys.argv[1]); import formix_ci_dependency; '
                        'assert formix_ci_dependency.VALUE == "installed successfully"', str(target)],
                       timeout=60)
    print('Installed pip and offline dependency install/import PASS', flush=True)

def check_macos_conversion(resources):
    import shutil
    import wave
    sys.path.insert(0, str(resources))
    from formix.engines import plan
    from formix.runtime_paths import macos_cache_root
    from formix.tasks import prepare_conversion_output, publish_file
    with tempfile.TemporaryDirectory() as output:
        source = Path(output) / 'sample.wav'
        with wave.open(str(source), 'wb') as wav:
            wav.setparams((1, 2, 8000, 0, 'NONE', ''))
            wav.writeframes(bytes(16000))
        destination, stage = prepare_conversion_output(output)
        try:
            assert not stage.resolve().is_relative_to(resources.resolve())
            assert stage.parent == macos_cache_root() / 'conversion'
            cmd, encoded = plan('音频转换', source, 'flac', None, stage, None)
            run_checked(cmd, timeout=60)
            saved = publish_file(encoded, destination / 'sample.flac')
            assert saved.read_bytes().startswith(b'fLaC')
        finally:
            shutil.rmtree(stage)
    print('Installed FFmpeg conversion and publication PASS', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('interpreter')
    parser.add_argument('--macos-resources', type=Path)
    args = parser.parse_args()
    check(args.interpreter)
    if args.macos_resources:
        check_macos_conversion(args.macos_resources)
