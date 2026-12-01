"""Voice mode without gaps (server/speech_pipeline.py): the text never waits for the voice, pieces are spoken one
at a time in order while the next is synthesized, the first piece is the first sentence, later pieces gather
sentences, the player hears "end" once, and a barge-in drops what is still queued."""
import asyncio

from lucy.server import speech_pipeline as S


def _run(coro):
    return asyncio.run(coro)


def test_pieces_first_sentence_then_bigger_groups():
    async def go():
        p = S.SpeechPipeline(lambda t: _none(), min_chars=60)
        for tok in "Sure! I can help . Python 3.14 is out. It adds things. And more things here. Last bit".split(" "):
            p.feed(tok + " ")
        p.flush()
        return p.pieces
    pieces = _run(go())
    assert pieces[0] == "Sure!"                                         # starts talking right away
    assert all("3." not in x or "3.14" in x for x in pieces)            # "3.14" is never cut at "3."
    assert all(len(x) >= 60 for x in pieces[1:-1])                      # the middle pieces are grouped
    assert pieces[-1].endswith("Last bit")                              # the tail without a full stop is spoken too
    assert " ".join(pieces).split() == "Sure! I can help . Python 3.14 is out. It adds things. And more things here. Last bit".split()


def test_a_very_long_sentence_is_cut_at_a_comma():
    async def go():
        p = S.SpeechPipeline(lambda t: _none(), min_chars=50, max_chars=80)
        p.feed("Yes. " + "this goes on, and on, and on " * 8)
        return p.pieces
    pieces = _run(go())
    assert pieces[0] == "Yes." and len(pieces) >= 2 and all(len(x) <= 80 for x in pieces)


async def _none():
    return
    yield


def test_text_never_waits_and_pieces_are_spoken_in_order_one_at_a_time():
    spoken, live, peak, ended = [], [0], [0], []

    async def synth(text):
        live[0] += 1
        peak[0] = max(peak[0], live[0])
        await asyncio.sleep(0.05)                                       # synthesis takes a while
        spoken.append(text)
        live[0] -= 1
        yield f"media:{text[:5]}"

    async def go():
        p = S.SpeechPipeline(synth, end_stream=lambda: ended.append(1), min_chars=10)
        t0 = asyncio.get_running_loop().time()
        for s in ("First one. ", "Second sentence here. ", "Third sentence here. ", "Fourth sentence here. "):
            p.feed(s)
        fed_in = asyncio.get_running_loop().time() - t0
        media = [m async for m in p.finish()]
        return fed_in, media, p.pieces
    fed_in, media, pieces = _run(go())
    assert fed_in < 0.02                                                # feed() never waited for speech
    assert spoken == pieces and peak[0] == 1                            # in order, never two at once
    assert len(media) == len(pieces) and ended == [1]                   # the player heard "end" once


def test_barge_in_drops_the_rest():
    hushed, spoken = [False], []

    async def synth(text):
        spoken.append(text)
        hushed[0] = True                                                # the user pressed the mic now
        await asyncio.sleep(0)
        yield ""

    async def go():
        p = S.SpeechPipeline(synth, is_hushed=lambda: hushed[0], min_chars=5)
        for s in ("One. ", "Two more. ", "Three more. "):
            p.feed(s)
        [m async for m in p.finish()]
    _run(go())
    assert spoken == ["One."]


def test_a_failing_piece_does_not_stop_the_others():
    spoken = []

    async def synth(text):
        if text.startswith("Bad"):
            raise RuntimeError("TTS hiccup")
        spoken.append(text)
        yield ""

    async def go():
        p = S.SpeechPipeline(synth, min_chars=5)
        for s in ("Hi. ", "Bad piece here. ", "Good piece here. "):
            p.feed(s)
        [m async for m in p.finish()]
    _run(go())
    assert spoken == ["Hi.", "Good piece here."]


def test_nothing_to_say_means_no_end_and_cancel_is_safe():
    ended = []

    async def go():
        p = S.SpeechPipeline(lambda t: _none(), end_stream=lambda: ended.append(1))
        [m async for m in p.finish()]
        p.cancel()
    _run(go())
    assert ended == []
