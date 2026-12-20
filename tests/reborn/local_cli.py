"""Opt-in real OpenCode and Claude Code CLI smoke test against a loopback model, no provider keys."""

import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "skills/reborn/scripts/runtime.py"
verdict = json.dumps(
    {"status": "passed", "summary": "fixture", "evidence": ["fixture value is 8"]}
)


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def claude_reply(self, body, reply):
        msg = {
            "id": "msg_fixture",
            "type": "message",
            "role": "assistant",
            "model": body["model"],
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def event(name, **fields):
            self.wfile.write(
                (
                    "event: "
                    + name
                    + "\ndata: "
                    + json.dumps(dict(type=name, **fields))
                    + "\n\n"
                ).encode()
            )

        event("message_start", message=msg)
        event(
            "content_block_start", index=0, content_block={"type": "text", "text": ""}
        )
        event(
            "content_block_delta",
            index=0,
            delta={"type": "text_delta", "text": reply},
        )
        event("content_block_stop", index=0)
        event(
            "message_delta",
            delta={"stop_reason": "end_turn", "stop_sequence": None},
            usage={"output_tokens": 20},
        )
        event("message_stop")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = body.get("messages", [])
        planning = "无工具调度器" in json.dumps(messages, ensure_ascii=False)
        if planning:
            self.server.scheduler_tools.append(body.get("tools") or [])
        reply = '{"workflow":"build"}' if planning else verdict
        if self.path.startswith("/v1/messages"):
            self.claude_reply(body, reply)
            return
        tools = [x.get("function", {}).get("name") for x in body.get("tools", [])]
        if tools:
            self.server.scopes.append(set(tools))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def chunk(delta, finish=None):
            obj = {
                "id": "chatcmpl-local",
                "model": "fixture",
                "object": "chat.completion.chunk",
                "created": 1,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
            }
            self.wfile.write(("data: " + json.dumps(obj) + "\n\n").encode())

        chunk({"role": "assistant"})
        if tools and not any(m.get("role") == "tool" for m in messages):
            write = "write" in tools
            args = {"filePath": str(self.server.project / "value.txt")}
            if write:
                args["content"] = "8"
            chunk(
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call1",
                            "type": "function",
                            "function": {
                                "name": "write" if write else "read",
                                "arguments": json.dumps(args),
                            },
                        }
                    ]
                }
            )
            chunk({}, "tool_calls")
        else:
            if "write" in tools:
                reply = json.dumps(dict(json.loads(verdict), evidence_note=None))
            chunk({"content": reply})
            chunk({}, "stop")
        self.wfile.write(b"data: [DONE]\n\n")


def main():
    with (
        tempfile.TemporaryDirectory() as tmp,
        ThreadingHTTPServer(("127.0.0.1", 0), Provider) as srv,
    ):
        root = Path(tmp) / "project"
        root.mkdir()
        srv.project = root
        srv.scopes = []
        srv.scheduler_tools = []
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        cfg = {
            "provider": {
                "fixture": {
                    "npm": "@ai-sdk/openai-compatible",
                    "name": "Fixture",
                    "options": {
                        "baseURL": f"http://127.0.0.1:{srv.server_port}/v1",
                        "apiKey": "fixture",
                    },
                    "models": {"fixture": {"name": "fixture", "tool_call": True}},
                }
            },
            "model": "fixture/fixture",
            "small_model": "fixture/fixture",
            "enabled_providers": ["fixture"],
        }
        env = dict(
            os.environ,
            REBORN_STATE=tmp + "/state",
            OPENCODE_CONFIG_CONTENT=json.dumps(cfg),
            OPENCODE_DISABLE_MODELS_FETCH="1",
            OPENCODE_DISABLE_AUTOUPDATE="1",
            XDG_CONFIG_HOME=tmp + "/config",
            XDG_DATA_HOME=tmp + "/data",
            XDG_STATE_HOME=tmp + "/runtime",
            NO_PROXY="127.0.0.1",
            no_proxy="127.0.0.1",
        )
        env.update(
            ANTHROPIC_BASE_URL=f"http://127.0.0.1:{srv.server_port}",
            ANTHROPIC_AUTH_TOKEN="fixture",
            ANTHROPIC_API_KEY="fixture",
            CLAUDE_CONFIG_DIR=tmp + "/claude",
            CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
        )

        def cli(*args, data=None):
            result = subprocess.run(
                [sys.executable, "-B", SCRIPT, *args],
                env=env,
                cwd=root,
                input=json.dumps(data),
                text=True,
                capture_output=True,
                check=False,
            )
            if result.returncode not in (0, 2):
                print(result.stdout[-500:], result.stderr[:120], flush=True)
            return json.loads(result.stdout)

        for backend in ["opencode", "claude"]:
            srv.scheduler_tools.clear()
            route = cli(
                "route",
                "smoke-" + backend,
                "--backend",
                backend,
                "--write",
                "--timeout",
                "35",
                data="write value.txt with 8",
            )
            assert route["route"]["workflow"] == "build"
            assert srv.scheduler_tools and not any(srv.scheduler_tools), (
                srv.scheduler_tools
            )
            print(backend, "no tools at scheduler", flush=True)
        status = cli(
            "run",
            "smoke-opencode",
            "--backend",
            "opencode",
            "--timeout",
            "35",
            "--write",
        )
        assert status["complete"] and (root / "value.txt").read_text().strip() == "8"
        assert status["results"]["build"]["normalizations"] == [
            "ignored_null_evidence_note"
        ]
        assert srv.scopes[0] == {
            "read",
            "write",
            "edit",
            "glob",
            "grep",
        } and srv.scopes[-1] == {"read", "glob", "grep"}
        print("OpenCode write + read-only review passed", flush=True)
        assert (
            status["results"]["review"]["worker"]
            != status["results"]["build"]["worker"]
        )

        cli(
            "submit",
            "switch",
            data=[
                {"skill": "reborn-trace", "goal": "inspect value.txt"},
                {
                    "skill": "reborn-think",
                    "goal": "summarize findings",
                    "needs": ["T01"],
                },
            ],
        )
        partial = cli(
            "run",
            "switch",
            "--backend",
            "opencode",
            "--max-tasks",
            "1",
            "--timeout",
            "35",
        )
        assert partial["states"] == {"T01": "passed", "T02": "pending"}
        done = cli(
            "run",
            "switch",
            "--backend",
            "claude",
            "--model",
            "sonnet",
            "--timeout",
            "35",
        )
        assert done["complete"] and done["results"]["T02"]["backend"] == "claude"
        print("OpenCode -> Claude CLI continuation passed")


if __name__ == "__main__":
    main()
