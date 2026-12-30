"""Exercise the actual optional Langfuse v5 SDK against an isolated HTTP test double."""

from __future__ import annotations

import gzip
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

from evalgate.models import EvalRunReport, MetricSummary
from evalgate.tracing import EvalTracer


def test_replay_summary_is_submitted_and_read_back_with_real_sdk(monkeypatch):
    langfuse = pytest.importorskip("langfuse")
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
    from opentelemetry.sdk.trace import TracerProvider

    for name in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
    ):
        monkeypatch.delenv(name, raising=False)
    observed = []
    calls = []
    readbacks = []
    waits = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def json_response(self, body):
            payload = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            parsed = urlparse(self.path)
            calls.append(parsed.path)
            if parsed.path.endswith("/projects"):
                self.json_response(
                    {
                        "data": [
                            {
                                "id": "fixture-project",
                                "name": "Synthetic",
                                "organization": {"id": "fixture-org", "name": "Test Org"},
                                "metadata": {},
                            }
                        ]
                    }
                )
                return
            if "observations" in parsed.path:
                filters = parse_qs(parsed.query)
                expected = (filters.get("traceId") or filters.get("trace_id") or [None])[0]
                fields = (filters.get("fields") or ["core,basic"])[0].split(",")
                readbacks.append((expected, fields))
                # Real v5 excludes name for fields=core. Also emulate delayed
                # ingestion: a successful submission is not immediate readback.
                if len(readbacks) < 3:
                    self.json_response({"data": [], "meta": {}})
                    return
                rows = [
                    {
                        "id": span_id,
                        "traceId": trace_id,
                        **({"name": name} if "basic" in fields else {}),
                        "startTime": "2026-12-30T00:00:00Z",
                        "projectId": "fixture-project",
                        "type": "SPAN",
                    }
                    for span_id, trace_id, name in observed
                    if expected == trace_id
                ]
                self.json_response({"data": rows, "meta": {}})
                return
            self.send_error(404)

        def do_POST(self):
            calls.append(urlparse(self.path).path)
            data = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if self.headers.get("Content-Encoding") == "gzip":
                data = gzip.decompress(data)
            if "traces" in self.path:
                request = ExportTraceServiceRequest()
                request.ParseFromString(data)
                for resource in request.resource_spans:
                    for scope in resource.scope_spans:
                        for span in scope.spans:
                            observed.append((span.span_id.hex(), span.trace_id.hex(), span.name))
                self.send_response(200)
                self.send_header("Content-Type", "application/x-protobuf")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_error(404)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = None
    try:
        client = langfuse.Langfuse(
            public_key="pk-lf-fixture-transport",
            secret_key="sk-lf-fixture-transport",
            base_url=f"http://127.0.0.1:{server.server_port}",
            tracer_provider=TracerProvider(),
            otel_compression="none",
            timeout=5,
        )
        assert client.auth_check()
        tracer = EvalTracer(client=client, propagate_fn=langfuse.propagate_attributes)
        monkeypatch.setattr("evalgate.tracing.time", SimpleNamespace(sleep=waits.append))
        report = EvalRunReport(
            run_id="20261230-000001-a1b2c3",
            label="historical replay",
            adapter="live_http",
            observability_replay=True,
            source_run_id="source-run",
            total_cases=3,
            metrics=MetricSummary(),
        )
        assert tracer.record_replay(report)
        assert tracer.verified
        assert observed and {name for _, _, name in observed} == {"verify-observability"}
        assert any("observations" in call for call in calls)
        assert len(readbacks) == 3
        assert all("basic" in fields and "core" in fields for _, fields in readbacks)
        assert all(trace_id == observed[0][1] for trace_id, _ in readbacks)
        assert waits == [1, 2]
    finally:
        if client is not None:
            client.shutdown()
        server.shutdown()
        server.server_close()
        thread.join()
