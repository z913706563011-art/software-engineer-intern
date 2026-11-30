"""Run actual workflow shell bodies with controlled failing smoke/log commands."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

workflow = Path(sys.argv[1]).read_text()
steps = []
for block in re.split(r"(?m)^      - ", workflow)[1:]:
    name = block.splitlines()[0].removeprefix("name: ")
    run = re.search(r"(?m)^        run: \|\n((?:          .*\n|\n)+)", block + "\n")
    if run:
        steps.append((name, "\n".join(line[10:] for line in run[1].splitlines())))
explicit = bool(re.search(r"(?m)^defaults:\n  run:\n    shell: bash$", workflow))
shell = ["bash", "--noprofile", "--norc", "-eo", "pipefail"] if explicit else ["bash", "-e"]
with tempfile.TemporaryDirectory() as directory:
    base = Path(directory)
    (base / "scripts").mkdir()
    (base / "ci-evidence").mkdir()
    (base / "scripts/smoke_test.sh").write_text("echo 'controlled smoke failure'\nexit 37\n")
    docker = base / "docker"
    docker.write_text('#!/bin/sh\ncase "$2" in\nport) echo 127.0.0.1:1;;\nlogs) exit 8;;\ndown) touch "$CLEANUP_MARKER";;\nesac\n')
    docker.chmod(0o700)
    env = dict(os.environ, PATH=str(base)+os.pathsep+os.environ['PATH'], RUNNER_TEMP=str(base), CLEANUP_MARKER=str(base/'removed'))
    smoke = next(body for name,body in steps if name == 'Authenticated end-to-end smoke')
    probe = base/'step.sh'
    probe.write_text(smoke)
    smoke_result = subprocess.run([*shell,str(probe)],cwd=base,env=env,capture_output=True,text=True).returncode
    log_status = []
    for name,body in steps:
        if name.startswith(('Collect service logs','Remove owned resources')):
            probe.write_text(body)
            log_status.append(subprocess.run([*shell,str(probe)],cwd=base,env=env,capture_output=True,text=True).returncode)
    cleanup = (base/'removed').exists()
    result = dict(smoke_failure_propagated=smoke_result==37,smoke_exit=smoke_result,cleanup_after_log_failure=cleanup,cleanup_step_exits=log_status)
    print(json.dumps(result))
    sys.exit(0 if smoke_result==37 and cleanup else 1)
