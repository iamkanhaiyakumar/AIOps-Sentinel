import hashlib
import io
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from ai import datasets
from ai.datasets import check_bgl, check_hdfs, check_parser, tenths


def bgl(label, at, text="ok"):
    return (
        f"{label} {at} 2005.06.03 R02 2005-06-03-15.42.50.363779 R02 RAS KERNEL INFO {text}\n"
    ).encode()


def hdfs(clock, block, text="done"):
    return f"081109 {clock} 143 INFO dfs.DataNode: {text} blk_{block}\r\n".encode()


def test_bgl_counts_problems_in_the_data():
    repeated = bgl("-", 100)
    lines = [repeated, repeated, bgl("KERNDTLB", 200), bgl("-", 150), b"broken\n", b"\n"]
    report = check_bgl(lines + [bgl("-", 300, "x").replace(b"x", b"\xff")])
    assert (report["lines"], report["malformed_lines"], report["not_utf8_lines"]) == (7, 2, 1)
    assert report["top_alerts"] == {"KERNDTLB": 1}
    assert report["anomaly_share"] == 0.2
    assert (report["repeated_lines"], report["timestamps_going_back"]) == (1, 1)
    assert report["first"] == "1970-01-01T00:01:40+00:00"


def test_hdfs_joins_labels_to_blocks():
    labels = "BlockId,Label\nblk_-1,Normal\nblk_2,Anomaly\nblk_2,Normal\nblk_9,Anomaly\nblk_5,?\n"
    lines = [hdfs("203518", "-1"), hdfs("203519", 2), hdfs("203520", 7), b"broken\n"]
    lines += [b"081109 203521 1 INFO dfs.X: nothing\n", hdfs("203522", "-1")]
    report = check_hdfs(lines, io.StringIO(labels))
    assert (report["lines"], report["malformed_lines"], report["lines_without_block"]) == (6, 1, 1)
    assert (report["labelled_blocks"], report["repeated_labels"]) == (3, 1)
    assert (report["conflicting_labels"], report["invalid_labels"]) == (1, 1)
    assert (report["blocks_without_label"], report["labels_without_logs"]) == (1, 1)
    # Block -1 has lines on both sides of the cut, so it would leak into the test set.
    assert report["blocks_across_80_percent_cut"] == 1
    assert report["first"] == "2008-11-09T20:35:18+00:00"


def test_empty_data_is_reported_not_crashed():
    assert check_bgl([])["lines"] == 0
    assert check_hdfs([], io.StringIO("BlockId,Label\n"))["anomaly_share"] == 0
    assert check_parser([])["grouping_accuracy"] == 0


def test_tenths_keep_the_order():
    assert tenths([False] * 90 + [True] * 10) == [0.0] * 9 + [1.0]


def test_parser_scores():
    perfect = [("took 5 ms", "A"), ("took 6 ms", "A"), ("disk full", "B")]
    report = check_parser(perfect)
    assert (report["grouping_accuracy"], report["template_f1"], report["purity"]) == (1, 1, 1)
    # Two templates in one pattern: both are wrong, and only the larger one counts for purity.
    merged = check_parser([("took 5 ms", "A"), ("took 6 ms", "A"), ("took 7 ms", "B")])
    assert (merged["grouping_accuracy"], merged["template_f1"]) == (0, 0)
    assert merged["purity"] == 0.6667
    # One template split over two patterns.
    split = check_parser([("start now", "A"), ("start later", "A"), ("disk full", "B")])
    assert (split["grouping_accuracy"], split["purity"]) == (0.3333, 1)


def test_damaged_archives_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(datasets, "RAW", tmp_path)
    path = datasets.archive("BGL")
    path.parent.mkdir()
    with zipfile.ZipFile(path, "w") as files:
        files.writestr("BGL.log", bgl("-", 100))
    with pytest.raises(ValueError, match="checksum"):
        datasets.check("BGL")
    digest = hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()
    monkeypatch.setitem(datasets.ARCHIVES, "BGL", (datasets.LOGHUB, digest))
    assert datasets.check("BGL")["lines"] == 1


@pytest.fixture
def zenodo(tmp_path, monkeypatch):
    """A local stand-in for Zenodo. Set `answer` to choose what it sends."""

    class Handler(BaseHTTPRequestHandler):
        answer = (200, b"archive")
        paths = []

        def do_GET(self):
            self.paths.append(self.path)
            self.send_response(self.answer[0])
            self.end_headers()
            self.wfile.write(self.answer[1])

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(datasets, "ZENODO", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setattr(datasets, "RAW", tmp_path)
    digest = hashlib.md5(b"archive", usedforsecurity=False).hexdigest()
    monkeypatch.setitem(datasets.ARCHIVES, "BGL", (datasets.LOGHUB, digest))
    yield Handler
    server.shutdown()
    server.server_close()


def test_download_happens_once(zenodo):
    assert datasets.download("BGL") is True
    assert datasets.archive("BGL").read_bytes() == b"archive"
    assert datasets.download("BGL") is False
    assert zenodo.paths == ["/records/8196385/files/BGL.zip?download=1"]


@pytest.mark.parametrize(
    ("answer", "error"), [((403, b"no"), "in a browser"), ((200, b"damaged"), "checksum")]
)
def test_failed_downloads_leave_no_archive(zenodo, answer, error):
    zenodo.answer = answer
    with pytest.raises((RuntimeError, ValueError), match=error):
        datasets.download("BGL")
    assert not datasets.archive("BGL").exists()
