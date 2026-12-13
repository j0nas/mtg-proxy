"""A Cameo switched off or out of reach mid-run, over Bluetooth and USB: the transports raise only
TransportError, the session knows which lines the machine finished, and nothing waits on a piece of
the cut still in the machine's buffer. Until 2026-12-13 a Cameo switched off mid-cut raised bleak's
own BleakError (or libusb's USBError), which no caller caught: a traceback (docs/lessons.md)."""

import threading
from dataclasses import replace

import pytest

from fake_cameo import BleakStandIn, Cameo, UsbStandIn
from mtgproxy.cameo import driver, geometry, proof, protocol, session
from mtgproxy.cameo.transport import BleTransport, RecordingTransport, TransportError, UsbTransport

FRAME = session.Frame(page_w=297, page_h=210, inset=5, width=287, height=200)


def heard(into: list[str]):
    return lambda msg, warn=False, detail=None: into.append(msg)


def connect(kind, monkeypatch, cameo):
    if kind == "ble":
        BleakStandIn(cameo).install(monkeypatch)
        return BleTransport.connect("CAMEO 5 ALPHA", lambda *a, **k: None, timeout=1)
    UsbStandIn(cameo).install(monkeypatch)
    return UsbTransport(lambda *a, **k: None)


def squares(n: int) -> list[geometry.Polyline]:
    """``n`` small squares in a row, each one line of the job, like a sheet's cards."""
    return [
        geometry.Polyline(((x, 20), (x + 10, 20), (x + 10, 30), (x, 30), (x, 20)))
        for x in (20 + 12 * i for i in range(n))
    ]


@pytest.mark.parametrize("kind", ["ble", "usb"])
def test_a_cameo_that_goes_off_raises_a_transport_error_and_closes_quietly(kind, monkeypatch):
    cameo = Cameo()
    t = connect(kind, monkeypatch, cameo)
    t.write(protocol.raw(protocol.STATUS))
    assert t.reply(1.0) == b"0\x03"
    cameo.switch_off()
    for _ in range(2):  # the write that finds it gone, and every one after it
        with pytest.raises(TransportError, match="Lost the connection to the Cameo"):
            t.write(b"M0,0\x03D20,20\x03")
            t.reply(1.0)  # USB: the reader thread saw it go
    t.close()  # releasing a device that is gone raises nothing


@pytest.mark.parametrize("kind", ["ble", "usb"])
def test_a_cameo_that_is_off_cant_be_connected_and_says_so(kind, monkeypatch):
    cameo = Cameo()
    cameo.switch_off()
    with pytest.raises(TransportError, match="Can't find the Cameo"):
        connect(kind, monkeypatch, cameo)


@pytest.mark.parametrize("kind", ["ble", "usb"])
def test_switched_off_mid_cut_the_job_stops_with_a_transport_error_and_knows_which_lines_were_cut(
    kind, monkeypatch
):
    monkeypatch.setattr(session, "CHUNK_BYTES", 64)  # a piece holds a square or two
    cameo = Cameo(off_at=4)
    t = connect(kind, monkeypatch, cameo)
    said: list[str] = []
    progress = session.Progress()
    job = session.Job(squares(8), FRAME, protocol.Blade())
    with pytest.raises(TransportError):
        driver.cut(job, t, session.SessionLog(None, echo=heard(said)), [(2.5, 2.5)], progress=progress)
    # The lines the machine finished: every command of theirs in a piece it cut through.
    finished = b"".join(cameo.finished).decode()
    per_line = session.line_commands(job)
    whole = 0
    while whole < len(per_line) and all(f"{c}\x03" in finished for c in per_line[whole]):
        whole += 1
    assert progress.sent and 0 < progress.done == whole < len(job.lines)
    assert len(cameo.pieces) == 3  # the fourth never arrived
    assert not any("send the Cameo home" in s for s in said)  # the stop says what to do, once


def test_a_ready_before_the_machine_starts_on_a_piece_is_not_taken_for_done(monkeypatch):
    """2026-12-02 and -13: the machine answered "ready" 0.3-0.7 s after a piece arrived, before it
    began cutting it, and the next piece went out on top of it; at the end of a sheet the driver
    went home and closed the link with the last two pieces still in the machine."""
    monkeypatch.setattr(session, "CHUNK_BYTES", 64)
    cameo = Cameo(late=True)
    t = connect("ble", monkeypatch, cameo)
    job = session.Job(squares(4), FRAME, protocol.Blade())
    s = session.Session(t, session.SessionLog(None))
    s.cut(job, count=True)
    t.close()
    assert len(cameo.pieces) > 2 and cameo.overlaps == 0
    assert cameo.finished == cameo.pieces and s.progress.done == len(job.lines)


def test_a_ready_that_holds_counts_even_unseen_moving(monkeypatch):
    """A piece the machine finishes between two polls: after READY_HOLD_S of "ready" it counts."""
    monkeypatch.setattr(session, "READY_HOLD_S", 0.2)
    t = RecordingTransport(lambda *a, **k: None, {b"\x1b\x05": b"0\x03"})
    t.queues = True
    s = session.Session(t, session.SessionLog(None))
    assert s.wait_ready(5, poll=0.05, started=False) == "ready"
    assert t.sent.count(b"\x1b\x05") >= 4


def test_no_reply_to_the_status_query_is_a_lost_connection():
    t = RecordingTransport(lambda *a, **k: None, {})  # a Cameo that went off before the link noticed
    with pytest.raises(TransportError, match="stopped answering"):
        session.Session(t, session.SessionLog(None)).status()


@pytest.mark.parametrize("kind", ["ble", "usb"])
def test_switched_off_while_the_proof_waits_stops_the_wait_on_its_own_thread(kind, monkeypatch):
    """The proof's answer used to be read by a thread of its own, which the stop left reading the
    terminal; now the wait polls the machine itself, and its poll finds the Cameo gone."""
    cameo = Cameo()
    t = connect(kind, monkeypatch, cameo)
    frame = replace(FRAME, targets=proof.targets(((150.0, 100.0),), 3.0, True))
    job = session.Job(squares(1), frame, protocol.Blade())
    threads = []

    def look(round_, rescan, tick):
        threads.append(threading.current_thread())
        tick()
        cameo.switch_off()
        tick()
        return "y"

    with pytest.raises(TransportError):
        driver.cut(job, t, session.SessionLog(None), [(2.5, 2.5)], look)
    assert threads == [threading.main_thread()]
