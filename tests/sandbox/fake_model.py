"""A stand-in for Claude's model: asks for the given commands, and prints what each one answered.

Usage: fake_model.py PORT COMMAND...
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

waiting = sys.argv[2:]
seen = set()


def reply(asked):
    """The events of one answer: a command to run, or the end."""
    if asked and waiting:
        number = len(waiting)
        block = {"type": "tool_use", "id": f"toolu_{number}", "name": "Bash", "input": {}}
        text = json.dumps({"command": waiting.pop(0), "description": "Run a test"})
        delta, stop = {"type": "input_json_delta", "partial_json": text}, "tool_use"
    else:
        block, stop = {"type": "text", "text": ""}, "end_turn"
        delta = {"type": "text_delta", "text": "Done."}
    message = {"id": "msg_1", "type": "message", "role": "assistant", "model": "stand-in"}
    message |= {"content": [], "stop_reason": None, "stop_sequence": None}
    message["usage"] = {"input_tokens": 1, "output_tokens": 1}
    yield "message_start", {"message": message}
    yield "content_block_start", {"index": 0, "content_block": block}
    yield "content_block_delta", {"index": 0, "delta": delta}
    yield "content_block_stop", {"index": 0}
    end = {"stop_reason": stop, "stop_sequence": None}
    yield "message_delta", {"delta": end, "usage": {"output_tokens": 1}}
    yield "message_stop", {}


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    do_GET = do_HEAD

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200)
        if "count_tokens" in self.path:
            self.end_headers()
            self.wfile.write(b'{"input_tokens": 1}')
            return
        for message in body["messages"]:
            for part in message["content"] if isinstance(message["content"], list) else []:
                if part.get("type") == "tool_result" and part["tool_use_id"] not in seen:
                    seen.add(part["tool_use_id"])
                    print(json.dumps(part["content"]), flush=True)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        # Claude also asks small questions of its own, without tools.
        for name, data in reply(any(t["name"] == "Bash" for t in body.get("tools", []))):
            line = json.dumps({"type": name, **data})
            self.wfile.write(f"event: {name}\ndata: {line}\n\n".encode())


ThreadingHTTPServer(("localhost", int(sys.argv[1])), Model).serve_forever()
