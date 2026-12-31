"""手元での試運転用。Vertex AIの代わりに、このPCのClaude Code（claude -p）を呼ぶ。
自分のログインで動くので、自分だけで使う。Cloud Runでは起動しない。"""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .llm import BaseLLM, LLMError

TIMEOUT_SEC = 240


def _command() -> str:
    found = os.getenv("CLAUDE_CODE_PATH") or shutil.which("claude")
    if not found:
        raise RuntimeError("claude が見つかりません。Claude Codeを入れるか、CLAUDE_CODE_PATH を設定してください")
    # Windowsの claude.cmd は引数の引用符を壊すので、中の実行ファイルを直接呼ぶ
    exe = Path(found).parent / "node_modules/@anthropic-ai/claude-code/bin/claude.exe"
    return str(exe) if os.name == "nt" and exe.exists() else found


class ClaudeCodeLLM(BaseLLM):
    def __init__(self):
        if os.getenv("K_SERVICE"):
            raise RuntimeError("claude_code は手元専用です。Cloud Runでは vertex を使ってください")
        self.command = _command()
        self.folder = tempfile.mkdtemp()  # 手元のCLAUDE.mdなどを読ませない

    def _ask(self, system, payload, schema, effort):
        # 質問文は標準入力で渡す。コマンドの一部にはしない。道具は1つも使わせない
        command = [
            self.command, "-p", "--model", self.model, "--effort", effort, "--system-prompt", system,
            "--json-schema", json.dumps(schema.model_json_schema()), "--output-format", "json",
            "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands",
            "--no-session-persistence",
        ]
        try:
            done = subprocess.run(command, input=json.dumps(payload, ensure_ascii=False), capture_output=True,
                                  text=True, encoding="utf-8", cwd=self.folder, timeout=TIMEOUT_SEC)
            reply = json.loads(done.stdout)
        except subprocess.TimeoutExpired as e:
            raise LLMError("Claude Codeの返答が時間内に返りませんでした") from e
        except json.JSONDecodeError as e:
            raise LLMError(f"Claude Codeが失敗しました: {done.stderr[:200]}") from e
        if reply.get("is_error") or not reply.get("structured_output"):
            raise LLMError(f"Claude Codeから使える回答がありません: {str(reply.get('result'))[:200]}")
        return schema.model_validate(reply["structured_output"])
