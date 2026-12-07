"""Server-side client for the official BigModel chat completions route."""
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

MODEL_NAME = "GLM-4.6V-Flash"
MODEL_ID = MODEL_NAME.lower()
API_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"


class ModelError(RuntimeError):
    def __init__(self, message, status=502, provider_code=None):
        super().__init__(message)
        self.status = status
        self.provider_code = provider_code


def complete(key, messages, max_tokens=4096):
    body = {
        "model": MODEL_ID,
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": message["content"]}]}
            if message["role"] == "user" else message
            for message in messages
        ],
        "stream": False,
        "thinking": {"type": "disabled"},
        "do_sample": False,
        "max_tokens": max_tokens,
    }
    request = Request(API_URL, json.dumps(body, ensure_ascii=False).encode("utf-8"), {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }, method="POST")
    try:
        with urlopen(request, timeout=45) as response:
            reply = json.load(response)
        choice = reply["choices"][0]
        if choice.get("finish_reason") == "length":
            raise ModelError("智谱返回的内容被截断，请缩小问题范围后重试。")
        text = choice["message"]["content"]
        if not isinstance(text, str) or not text.strip():
            raise ModelError("智谱未返回可用文本，请调整问题后重试。")
    except HTTPError as error:
        if error.code in {401, 403}:
            raise ModelError("智谱拒绝了密钥或模型权限。请在「模型连接」中检查 API Key。", 401) from error
        if error.code == 429:
            try:
                code = str(json.loads(error.read(8192))["error"]["code"])
            except (ValueError, KeyError, TypeError, OSError):
                code = ""
            if not code.isascii() or not code.isdecimal() or len(code) > 8:
                code = None
            message = "智谱接口当前限流，请稍后再试。"
            if code == "1305":
                message = f"智谱 {MODEL_NAME} 当前访问量过大（1305），请稍后再试。"
            raise ModelError(message, 429, code) from error
        raise ModelError(f"智谱接口返回 HTTP {error.code}，请稍后重试。") from error
    except (URLError, TimeoutError, OSError) as error:
        raise ModelError("无法连接智谱接口，请检查网络后重试。") from error
    except (ValueError, TypeError, KeyError, IndexError, AttributeError) as error:
        raise ModelError("智谱返回的响应格式无效，请重试。") from error
    return {
        "content": text,
        "model": reply.get("model") or MODEL_ID,
        "request_id": reply.get("request_id") or reply.get("id"),
    }
