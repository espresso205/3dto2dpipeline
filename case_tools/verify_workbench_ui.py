"""Run real UI interactions against an ephemeral library on loopback."""

import re
import socket
import threading
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from playwright.sync_api import sync_playwright

from cad_pipeline.storage import connect
from cad_pipeline.workbench.api import create_app


def main():
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        app = create_app(tmp)
        lib = app.state.library
        lib.save(
            "job",
            "job-test",
            {
                "id": "job-test",
                "source": "upload",
                "state": "completed",
                "created": "2026-12-01",
                "request": {"filename": "删除测试.step"},
            },
        )
        lib.save(
            "evaluation",
            "eval-test",
            {
                "id": "eval-test",
                "state": "completed",
                "kind": "step_submission",
                "title": "测试评分",
                "created": "2027-01-01",
                "case": "Q01",
                "score": 89,
                "case_name": "测试题",
            },
        )
        with closing(connect(Path(tmp))) as db, db:
            sha = "b" * 64
            db.execute("INSERT INTO models VALUES (?,1,'2026')", (sha,))
            db.execute(
                "INSERT INTO sources VALUES ('local','1','DELETE-TEST.step',1,'',?,'fetched',NULL,'2026')",
                (sha,),
            )
            db.execute(
                "INSERT INTO drawings VALUES (?,'test','failed',NULL,'2026')", (sha,)
            )
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        address = "http://127.0.0.1:" + str(sock.getsockname()[1]) + "/#"
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        for _ in range(150):
            if server.started:
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("Workbench did not start")
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1440, "height": 950})
        page.set_default_timeout(15000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def opened(path, selector):
            page.goto(address + path)
            page.locator(selector).first.wait_for()
            assert not errors, errors
            assert not re.search(
                r"SHA-256|nx75-gb-|Traceback|\b[0-9a-f]{64}\b|配置来源与技术详情|并行进程|批次报告",
                page.locator("body").inner_text(),
            )

        def delete(selector):
            control = page.locator(selector).first.get_by_text("彻底删除", exact=True)
            control.click()
            page.locator("#dialog-actions .cancel").click()
            control.click()
            with page.expect_response(
                lambda res: (
                    res.url.endswith("/permanent") and res.request.method == "DELETE"
                )
            ) as response:
                page.locator("#dialog-actions [type=submit]").click()
            assert response.value.status == 200, response.value.text()
            page.locator("dialog").wait_for(state="hidden")
            assert not errors, errors

        try:
            opened("parts/processing", "#cards article")
            page.locator("#search").fill("DELETE-TEST")
            assert (
                page.locator("#cards").get_by_text("彻底删除", exact=True).count() == 1
            )
            delete("#cards article")
            page.locator("#cards").get_by_text("DELETE-TEST", exact=True).wait_for(
                state="detached"
            )
            opened("sources", "#jobs .record")
            page.locator("#jobs").get_by_text("移入回收站", exact=True).click()
            page.locator("#dialog-actions [type=submit]").click()
            page.locator("#jobs .record").wait_for(state="detached")
            page.locator("#job-trash summary").click()
            delete("#job-trash .management-row")
            opened("datasets", ".pack-record")
            delete(".pack-record")
            opened("runs/eval-test", "#run-info h2")
            delete("#run-info")
            page.locator("#run-info").get_by_text("测试评分", exact=True).wait_for(
                state="detached"
            )
            assert not errors, errors
            print("All four browser deletion flows passed")
        finally:
            browser.close()
            server.should_exit = True
            thread.join(5)


if __name__ == "__main__":
    main()
