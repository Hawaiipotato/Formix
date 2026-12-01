"""Drive the installed Mac GUI from the disposable Actions runner."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import uuid


def apple_script(script, *args):
    return subprocess.run(['/usr/bin/osascript', '-', *map(str, args)], input=script,
                          text=True, capture_output=True, timeout=12)


CHECK_CONSENT = """
tell application "System Events"
    repeat with agent in (every application process whose name is "UserNotificationCenter" or name is "SecurityAgent" or name is "CoreServicesUIAgent")
        repeat with w in windows of agent
            set messageText to ""
            set denyButton to missing value
            repeat with el in (entire contents of w)
                if role of el is "AXStaticText" then set messageText to messageText & " " & (value of el as text)
                if role of el is "AXButton" and name of el is in {"Don’t Allow", "Don't Allow", "不允许"} then set denyButton to contents of el
            end repeat
            if (messageText contains "Formix" or messageText contains "格式转换通" or messageText contains "Python") and (messageText contains "Documents" or messageText contains "文稿") and denyButton is not missing value then
                click denyButton
                return "observed and denied: " & messageText
            end if
        end repeat
    end repeat
end tell
return "not observed"
"""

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
    evidence = logs / f'{phase}-video.log'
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
                        observed = apple_script(CHECK_CONSENT)
                        consent = observed.stdout.strip() if not observed.returncode else 'observer unavailable: ' + observed.stderr.strip()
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
