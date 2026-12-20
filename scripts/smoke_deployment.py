"""Exercise a built image with isolated, synthetic storage and no external network."""

import argparse
import json
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4


def docker(*arguments: str) -> str:
    return subprocess.run(
        ["docker", *arguments], check=True, capture_output=True, text=True, timeout=90
    ).stdout.strip()


def smoke(image: str) -> None:
    name = "copilot-stats-smoke-" + uuid4().hex
    volume = name + "-data"
    environment = (
        "-e",
        "DATA_PROVIDER=opentelemetry",
        "-e",
        "GITHUB_USERNAME=smoke-user",
        "-e",
        "OTEL_INGEST_TOKEN=synthetic-smoke-token",
        "-e",
        "DATABASE_URL=sqlite:////app/data/copilot_stats.db",
    )
    with TemporaryDirectory(prefix=name) as directory:
        config = Path(directory) / "config.yml"
        config.write_text(
            "app:\n  username: smoke-user\ndata_source:\n  provider: opentelemetry\n"
            "  opentelemetry:\n    enabled: true\n",
            encoding="utf-8",
        )
        docker("volume", "create", volume)
        try:
            common = (
                "--network",
                "none",
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges:true",
                "-v",
                volume + ":/app/data",
                *environment,
            )
            docker("run", "--rm", *common, image, "alembic", "upgrade", "head")
            docker(
                "run",
                "-d",
                "--name",
                name,
                *common,
                "--tmpfs",
                "/tmp:size=16m",
                "-v",
                str(config) + ":/app/config/config.yml:ro",
                image,
            )

            def execute(code: str) -> str:
                return docker("exec", name, "python", "-c", code)

            def ready() -> None:
                deadline = time.monotonic() + 30
                while True:
                    try:
                        execute(
                            "import urllib.request; "
                            "urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=2)"
                        )
                        return
                    except subprocess.CalledProcessError:
                        if time.monotonic() >= deadline:
                            raise
                        time.sleep(1)

            ready()
            private_content = "synthetic-private-content"
            point = {
                "resourceMetrics": [
                    {
                        "scopeMetrics": [
                            {
                                "metrics": [
                                    {
                                        "name": "otel.tokens.input",
                                        "unit": "tokens",
                                        "sum": {
                                            "aggregationTemporality": 1,
                                            "dataPoints": [
                                                {
                                                    "timeUnixNano": str(time.time_ns()),
                                                    "asInt": "123",
                                                    "attributes": [
                                                        {
                                                            "key": "prompt",
                                                            "value": {
                                                                "stringValue": private_content,
                                                            },
                                                        }
                                                    ],
                                                }
                                            ],
                                        },
                                    }
                                ]
                            }
                        ]
                    }
                ],
            }
            execute(
                "import urllib.request, urllib.error; "
                f"payload={json.dumps(point).encode()!r}\n"
                "url='http://127.0.0.1:8000/metrics/otlp/v1/metrics'\n"
                "try:\n"
                " urllib.request.urlopen(urllib.request.Request(url, data=payload))\n"
                " raise AssertionError('Unauthenticated ingestion accepted')\n"
                "except urllib.error.HTTPError as error:\n"
                " assert error.code == 401\n"
                "for _ in range(2):\n"
                " request=urllib.request.Request(url, data=payload, headers={"
                "'Authorization':'Bearer synthetic-smoke-token',"
                "'Content-Type':'application/json'})\n"
                " assert urllib.request.urlopen(request).read() == b'{}'\n"
            )
            verify = (
                "import json, urllib.request\n"
                "with urllib.request.urlopen('http://127.0.0.1:8000/api/smoke-user') as r:\n"
                " assert r.headers['X-Content-Type-Options'] == 'nosniff'\n"
                " body=r.read()\n"
                " assert json.loads(body)['metrics'][0]['value'] == '123'\n"
                " assert b'synthetic-private-content' not in body\n"
                "with urllib.request.urlopen('http://127.0.0.1:8000/smoke-user.svg') as r:\n"
                " assert b'123' in r.read()\n"
            )
            execute(verify)
            docker("restart", name)
            ready()
            execute(verify)
            docker("exec", name, "python", "-m", "scripts.backup_database", "/app/data/backup.db")
            execute(
                "import sqlite3\n"
                "with sqlite3.connect('/app/data/backup.db') as db:\n"
                " assert db.execute('PRAGMA quick_check').fetchall() == [('ok',)]\n"
                " assert db.execute('SELECT numeric_value FROM metric_observations')"
                ".fetchall() == [('123',)]\n"
            )
        finally:
            # Remove only resources created under this invocation's unique names.
            result = subprocess.run(
                ["docker", "inspect", name], capture_output=True, text=True, timeout=30
            )
            if result.returncode == 0:
                docker("rm", "-f", name)
            docker("volume", "rm", volume)
    print(
        "Deployment smoke passed: migrations, readiness, auth, deduplication, privacy, "
        "SVG/API, restart persistence, and checked backup"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    smoke(parser.parse_args().image)


if __name__ == "__main__":
    main()
