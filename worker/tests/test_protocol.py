import json

import pytest

from auto_nobg_worker.protocol import (
    ErrorKind,
    WorkerError,
    encode_message,
    error_message,
    parse_job,
    parse_request,
)

JOB = {
    "job_id": "j1",
    "model_id": "feynobg",
    "width": 2,
    "height": 2,
    "decode_argv": ["ffmpeg"],
    "outputs": [{"kind": "matte", "pix_fmt": "gray", "path": "m.mov", "encode_argv": ["ffmpeg"]}],
}


def test_request_round_trip():
    line = encode_message({"id": 7, "method": "hello", "params": {}})
    assert line.endswith(b"\n") and line.count(b"\n") == 1
    request = parse_request(line)
    assert (request.id, request.method, request.params) == (7, "hello", {})


@pytest.mark.parametrize(
    ("line", "kind"),
    [
        ("{nope", ErrorKind.PARSE_ERROR),
        ("[1]", ErrorKind.BAD_REQUEST),
        ('{"jsonrpc":"2.0","method":"hello"}', ErrorKind.BAD_REQUEST),
        ('{"jsonrpc":"2.0","id":"1","method":"hello"}', ErrorKind.BAD_REQUEST),
        ('{"jsonrpc":"2.0","id":1,"method":"hello","params":[]}', ErrorKind.BAD_REQUEST),
    ],
)
def test_bad_requests(line, kind):
    with pytest.raises(WorkerError) as error:
        parse_request(line)
    assert error.value.kind is kind


def test_job_defaults():
    spec = parse_job(JOB)
    assert (spec.device, spec.batch_size, spec.half) == ("auto", 1, True)
    assert (spec.prompt, spec.frames, spec.temporal_smooth) == (None, None, 0.0)


@pytest.mark.parametrize(
    "change",
    [
        {"temporal_smooth": 1.0},
        {"width": 0},
        {"batch_size": True},
        {"device": "tpu"},
        {"outputs": []},
        {"decode_argv": "ffmpeg -i x"},
        {"outputs": [{**JOB["outputs"][0], "pix_fmt": "rgb24"}]},
    ],
)
def test_job_rejects(change):
    with pytest.raises(WorkerError) as error:
        parse_job({**JOB, **change})
    assert error.value.kind is ErrorKind.BAD_REQUEST


def test_error_wire_format():
    error = WorkerError(ErrorKind.OOM, "out of memory", "trace")
    wire = json.loads(encode_message(error_message(3, error)))
    assert wire == {
        "jsonrpc": "2.0",
        "id": 3,
        "error": {
            "code": 1011,
            "message": "out of memory",
            "data": {"kind": "OOM", "detail": "trace"},
        },
    }


def test_error_codes_match_protocol_doc():
    from pathlib import Path

    doc = Path(__file__).resolve().parents[2] / "docs" / "protocol.md"
    rows = [line.split("|") for line in doc.read_text(encoding="utf-8").splitlines()]
    table = {
        row[2].strip().strip("`"): int(row[1])
        for row in rows
        if len(row) > 3 and row[1].strip().lstrip("-").isdigit()
    }
    assert table == {kind.value: kind.code for kind in ErrorKind}
