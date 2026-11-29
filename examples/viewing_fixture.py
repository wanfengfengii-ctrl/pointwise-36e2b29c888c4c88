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
    with exhibition_workspace(port) as workspace:
        yield workspace["control"], workspace["observer"], workspace["signer"]


@contextmanager
def exhibition_workspace(port=0):
    with TemporaryDirectory(prefix="qinghe-viewing-") as workspace, ExitStack() as stack:
        directory = Path(workspace)
        program = directory / "exhibition.sqlite"
        screens = directory / "screens.sqlite"
        observer = stack.enter_context(running("observer", display_path=screens))
        signer = stack.enter_context(running("signer", db_path=program, source=observer))
        control = stack.enter_context(
            running("control", db_path=program, display_path=screens, port=port))
        yield {"control": control, "observer": observer, "signer": signer,
               "program_db": program, "display_db": screens}


def scenario(control, observer, signer, day):
    """Exercise the full viewing-order protection and issuance chain."""
    revision = day["revision"]
    # 甲实显默认版 P，乙实显 R。
    dispatch(control, day, "A", "P", "v-a-p")
    expect(control, "/present", body={"screen": "A", "action": "v-a-p"})
    dispatch(control, day, "B", "R", "v-b-r")
    expect(control, "/present", body={"screen": "B", "action": "v-b-r"})
    start = expect(control, "/viewing/start", body={
        "viewing": "V1", "session": day["session"],
        "revision": revision, "picture": "P",
    })
    # 同号同参原样复领；改参冲突。
    expect(control, "/viewing/start", body={
        "viewing": "V1", "session": day["session"],
        "revision": revision, "picture": "P",
    })
    expect(control, "/viewing/start", body={
        "viewing": "V1", "session": day["session"],
        "revision": revision, "picture": "X",
    }, status=409)
    # 开单后给乙派发默认版 P（仅派发不算接住）。
    dispatch(control, day, "B", "P", "v-b-p")
    # 甲先请求切 X：乙尚未实显，拒绝并保留原屏面。
    dispatch(control, day, "A", "X", "v-a-x")
    expect(control, "/present", body={"screen": "A", "action": "v-a-x"}, status=409)
    assert expect(observer, "/observe", query={"screen": "A"})["sample"]["picture"] == "P"
    # 乙先实显同原图的另一稿版 P：同图异稿不算接住，甲仍不可退出。
    dispatch(control, day, "B", "P", "v-b-p-other", revision=day["other_revision"])
    expect(control, "/present", body={"screen": "B", "action": "v-b-p-other"})
    expect(control, "/present", body={"screen": "A", "action": "v-a-x"}, status=409)
    # 乙实显默认版 P 后，甲用原动作切 X 成功。
    expect(control, "/present", body={"screen": "B", "action": "v-b-p"})
    expect(control, "/present", body={"screen": "A", "action": "v-a-x"})
    assert expect(observer, "/observe", query={"screen": "B"})["sample"]["revision"] == revision
    # 甲切回 P 接住，乙完成 P -> R -> P：乙的第一次 P 不覆盖它已离画的区间。
    dispatch(control, day, "A", "P", "v-a-p-back")
    expect(control, "/present", body={"screen": "A", "action": "v-a-p-back"})
    dispatch(control, day, "B", "R", "v-b-r-again")
    expect(control, "/present", body={"screen": "B", "action": "v-b-r-again"})
    dispatch(control, day, "B", "P", "v-b-p-again")
    second_p = expect(control, "/present", body={"screen": "B", "action": "v-b-p-again"})
    # 甲再让出，乙成为唯一实显指定稿页的屏（用新动作，旧动作复领只回历史原执）。
    dispatch(control, day, "A", "X", "v-a-x-again")
    expect(control, "/present", body={"screen": "A", "action": "v-a-x-again"})
    assert expect(observer, "/observe", query={"screen": "A"})["sample"]["picture"] == "X"
    # 乙是唯一实显指定稿页的屏时，清屏重开被拒绝；暂不可读不改变屏面。
    expect(control, "/device/reopen", body={"screen": "B"}, status=409)
    expect(control, "/device/readability", body={"screen": "B", "readable": False})
    assert expect(observer, "/observe", query={"screen": "B"})["sample"] is None
    expect(control, "/device/reopen", body={"screen": "B"}, status=409)
    expect(control, "/device/readability", body={"screen": "B", "readable": True})
    assert expect(observer, "/observe", query={"screen": "B"})["sample"]["occurrence"] == \
        second_p["presentation"]["occurrence"]
    finish = expect(control, "/viewing/finish", body={"viewing": "V1"})
    # 重复结单返回原回执；未知代看号 404。
    expect(control, "/viewing/finish", body={"viewing": "V1"})
    expect(control, "/viewing/finish", body={"viewing": "nope"}, status=404)
    # 结单后两屏都换走，证据链仍须可签出。
    dispatch(control, day, "B", "R", "v-b-r-end")
    expect(control, "/present", body={"screen": "B", "action": "v-b-r-end"})
    evidence = expect(observer, "/viewing/evidence", query={"viewing": "V1"})
    assert evidence["start"] == start["start"] and evidence["end"] == finish["end"]
    assert evidence["start"] < evidence["end"]
    assert [segment["to"] for segment in evidence["segments"][:-1]] == \
        [segment["from"] for segment in evidence["segments"][1:]]
    assert evidence["segments"][0]["from"] == evidence["start"]
    assert evidence["segments"][-1]["to"] == evidence["end"]
    # 观察端暂时不可达：取件待核；恢复后原号签出并可复领。
    import socket
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        dead_port = probe.getsockname()[1]
    with TemporaryDirectory(prefix="qinghe-viewing-offline-") as workspace:
        offline = Path(workspace) / "offline.sqlite"
        with running("signer", db_path=offline,
                     source=f"http://127.0.0.1:{dead_port}") as away:
            pending = expect(away, "/viewing/issue", body={"viewing": "V1"})
            assert pending == {"viewing": "V1", "state": "pending", "artifact": None}
    issued = expect(signer, "/viewing/issue", body={"viewing": "V1"})
    assert issued["state"] == "issued", issued
    artifact = issued["artifact"]
    assert artifact["number"] == "viewing:V1"
    assert artifact["segments"] == [
        {key: segment[key] for key in (
            "from", "to", "screen", "occurrence", "action", "revision", "picture", "artwork")}
        for segment in evidence["segments"]
    ]
    assert expect(signer, "/viewing/issue", body={"viewing": "V1"}) == issued
    # 结单后可开下一张代看单。
    dispatch(control, day, "B", "P", "v-b-p-next")
    expect(control, "/present", body={"screen": "B", "action": "v-b-p-next"})
    next_start = expect(control, "/viewing/start", body={
        "viewing": "V2", "session": day["session"],
        "revision": revision, "picture": "P",
    })
    expect(control, "/viewing/finish", body={"viewing": "V2"})
    return {"start": start, "finish": finish, "evidence": evidence,
            "artifact": artifact, "next_start": next_start}


def demo(control, observer, signer):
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
    result = scenario(control, observer, signer, day)
    print(json.dumps({"viewing": result}, ensure_ascii=False))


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
            demo(control, observer, signer)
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
