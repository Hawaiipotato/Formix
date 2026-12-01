"""Drive the installed Mac GUI from the disposable Actions runner."""
import json
from datetime import datetime
import os
from pathlib import Path
import subprocess
import tempfile
import time
import uuid


def apple_script(script, *args):
    return subprocess.run(['/usr/bin/osascript', '-', *map(str, args)], input=script,
                          text=True, capture_output=True, timeout=12)


CHOOSE_FOLDER = """
on run argv
    set targetPid to (item 1 of argv) as integer
    set folderPath to item 2 of argv
    tell application "System Events"
        set client to first application process whose unix id is targetPid
        set frontmost of client to true
        keystroke "g" using {command down, shift down}
        delay 0.5
        keystroke folderPath
        delay 0.5
        key code 36
        delay 0.6
        key code 36
    end tell
end run
"""


def check_video(installed, state, control, logs, phase):
    from test_native_updates import write_control
    assert os.geteuid() != 0, 'Video test requires an ordinary desktop user'
    ffmpeg = str(installed / 'vendor/ffmpeg')
    diagnostic = next((Path.home() / 'Library/Logs/Formix').glob(f"formix-*-{state['pid']}.log"))
    records = diagnostic.read_text(encoding='utf-8').splitlines()
    def timestamp(event):
        record = next(line for line in records if f' {event} {{' in line)
        return datetime.strptime(record[:23], '%Y-%m-%d %H:%M:%S,%f')
    elapsed = (timestamp('first_window_paint') - timestamp('application_start')).total_seconds()
    print(f'{phase}: application startup log to first window paint: {elapsed:.3f}s', flush=True)
    evidence = logs / f'{phase}-video.log'
    observer = logs.parents[2] / 'consent-observer'
    if not observer.exists():
        subprocess.run(['swiftc', str(Path(__file__).with_name('macos_consent_probe.swift')),
                        '-o', str(observer)], check=True, timeout=120)
    with tempfile.TemporaryDirectory(prefix='formix-video-') as work:
        work = Path(work)
        denied = work / 'read-only'
        denied.mkdir(mode=0o555)
        saved = work / 'saved'
        saved.mkdir()
        for kind, target in [('documents', Path.home() / 'Documents'), ('read-only', denied)]:
            source = work / f'formix-{uuid.uuid4().hex}.mp4'
            subprocess.run([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=96x64:rate=8',
                            '-f', 'lavfi', '-i', 'sine=frequency=440', '-t', '1', '-c:v', 'mpeg4',
                            '-c:a', 'alac', str(source)], check=True, timeout=30)
            offset = diagnostic.stat().st_size
            command = json.loads(control.read_text())
            command['video_test'] = {'source': str(source), 'destination': str(target)}
            write_control(control, command)
            picker_used = False
            consent = 'not observed'
            deadline = time.monotonic() + 65
            with evidence.open('a', encoding='utf-8') as report:
                print(kind, source.name, file=report, flush=True)
                while time.monotonic() < deadline:
                    with diagnostic.open('rb') as stream:
                        stream.seek(offset)
                        journal = stream.read().decode(errors='replace')
                    if control.with_suffix('.error').exists():
                        raise RuntimeError(control.with_suffix('.error').read_text())
                    if 'task_finish {' in journal:
                        break
                    if 'output_folder_picker_requested {' in journal and not picker_used:
                        time.sleep(1)
                        selected = apple_script(CHOOSE_FOLDER, state['pid'], saved)
                        print('Folder picker:', selected.returncode, selected.stderr, file=report, flush=True)
                        selected.check_returncode()
                        picker_used = True
                    elif kind == 'documents' and consent == 'not observed':
                        observed = subprocess.run([str(observer)], text=True, capture_output=True, timeout=10)
                        consent = observed.stdout.strip()
                        if observed.returncode and not consent.startswith('observer unavailable'):
                            raise RuntimeError('Could not inspect consent dialog: ' + observed.stderr)
                    time.sleep(0.4)
                print('System consent:', consent, '\n' + journal, file=report, flush=True)
            assert 'task_finish {' in journal and '"outcome": "file_done"' in journal, evidence
            assert journal.count('engine_start {') == 1, 'Expected one conversion process'
            assert kind != 'read-only' or picker_used, 'The denied save did not open a folder picker'
            output = (saved if picker_used else target) / source.with_suffix('.mkv').name
            def decoded_hash(path):
                return subprocess.check_output([ffmpeg, '-v', 'error', '-xerror', '-i', str(path),
                    '-map', '0:v:0', '-map', '0:a:0', '-f', 'streamhash', '-hash', 'sha256', '-'], timeout=30)
            try:
                hashes = decoded_hash(source)
                assert b'v,SHA256=' in hashes and b'a,SHA256=' in hashes and decoded_hash(output) == hashes
                print(phase, kind, 'decoded video/audio match; OS consent:', consent, flush=True)
            finally:
                # Only remove the unique test output.
                output.unlink(missing_ok=True)
