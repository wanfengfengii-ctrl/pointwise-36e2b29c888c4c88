import argparse
import base64
import json
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from examples.demo import expect, png, running


def prepare(control):
    session = "viewing-demo"
    sizes = {"A": [8, 6], "B": [6, 8]}
    draft = "viewing-pages"
    pages = []
    for picture, artwork, size, rgb, screens in (
        ("P", "p", (4, 3), (56, 109, 150), ("A", "B")),
        ("X", "x", (3, 4), (189, 94, 62), ("A",)),
        ("R", "r", (4, 4), (183, 140, 80), ("B",)),
    ):
        data = base64.b64encode(png(*size, rgb)).decode("ascii")
        expect(control, "/artwork", body={"artwork": artwork, "size": list(size), "data": data})
        pages.append({"picture": picture, "artwork": artwork,
                      "screens": {screen: sizes[screen] for screen in screens}})
    expect(control, "/draft", body={"draft": draft, "pages": pages})
    revision = expect(control, "/publish", body={"draft": draft})["revision"]
    other_revision = expect(control, "/publish", body={"draft": draft})["revision"]
    expect(control, "/session", body={"session": session, "screens": [
        {"screen": screen, "size": size} for screen, size in sizes.items()
    ]})
    entries = expect(control, "/plan", body={"session": session, "queues": {
        "A": [{"revision": revision, "picture": picture} for picture in ("P", "X")],
        "B": [{"revision": revision, "picture": picture} for picture in ("R", "P")]
        + [{"revision": other_revision, "picture": "P"}],
    }})["entries"]
    expect(control, "/open", body={"session": session})
    return {"session": session, "revision": revision,
            "other_revision": other_revision, "entries": entries}


def dispatch(control, day, screen, picture, action, *, revision=None):
    if revision is None:
        revision = day["revision"]
    item = next(entry["item"] for entry in day["entries"]
                if (entry["screen"], entry["revision"], entry["picture"]) == (screen, revision, picture))
    expect(control, "/turn", body={"session": day["session"], "screen": screen,
                                 "item": item, "action": action})
    return expect(control, "/dispatch", body={"action": action})


@contextmanager
def exhibition(port=0):
    with TemporaryDirectory(prefix="qinghe-viewing-") as workspace, ExitStack() as stack:
        directory = Path(workspace)
        program = directory / "exhibition.sqlite"
        screens = directory / "screens.sqlite"
        observer = stack.enter_context(running("observer", display_path=screens))
        signer = stack.enter_context(running("signer", db_path=program, source=observer))
        control = stack.enter_context(running("control", db_path=program, display_path=screens, port=port))
        yield control, observer, signer


def demo(control, observer):
    day = prepare(control)
    for screen, picture, action in (("A", "P", "a-p"), ("B", "R", "b-r")):
        dispatch(control, day, screen, picture, action)
        expect(control, "/present", body={"screen": screen, "action": action})
    dispatch(control, day, "B", "P", "b-p")
    before = expect(observer, "/observe", query={"screen": "B"})["sample"]
    expect(control, "/present", body={"screen": "B", "action": "b-p"})
    samples = [expect(observer, "/observe", query={"screen": screen})["sample"] for screen in ("A", "B")]
    if before["picture"] != "R" or day["revision"] == day["other_revision"] or any(
        (sample["session"], sample["revision"], sample["picture"], sample["artwork"])
        != (day["session"], day["revision"], "P", "p") for sample in samples
    ):
        raise AssertionError(f"The shared page did not appear on both screens: {samples!r}")
    print(json.dumps({"before": before, "shared_page": samples}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="Run the exhibition or its shared-page example")
    modes = parser.add_subparsers(dest="mode", required=True)
    serve = modes.add_parser("serve")
    serve.add_argument("--host", choices=("127.0.0.1",), required=True)
    serve.add_argument("--port", type=int, required=True)
    modes.add_parser("demo")
    args = parser.parse_args()
    if args.mode == "demo":
        with exhibition() as (control, observer, signer):
            demo(control, observer)
        return
    try:
        with exhibition(args.port) as (control, observer, signer):
            print(json.dumps({"control": control, "observer": observer, "signer": signer}), flush=True)
            import threading

            threading.Event().wait()
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
