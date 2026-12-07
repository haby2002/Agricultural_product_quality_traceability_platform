"""Client for OpenRouter's free model router."""
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from glm import ModelError

MODEL_ID = "openrouter/free"
MODEL_NAME = "OpenRouter Free"
API_URL = "https://openrouter.ai/api/v1/chat/completions"


def api_error(status):
    messages = {
        401: "OpenRouter 未通过密钥验证，请检查 API Key。",
        402: "OpenRouter 拒绝了请求，请检查账户积分和密钥额度。",
        403: "OpenRouter 拒绝了请求，请检查密钥权限和账户设置。",
        429: "OpenRouter 免费路由当前限流，请稍后再试。",
        502: "OpenRouter 暂未从上游模型取得回复，请稍后再试。",
        503: "OpenRouter 暂无可用的免费模型，请稍后再试。",
    }
    message = messages.get(status, f"OpenRouter 返回 HTTP {status}，请检查连接设置后重试。")
    return ModelError(message, status if status in messages else 502)


def complete(key, messages, max_tokens=8192):
    body = {
        "model": MODEL_ID,
        "messages": messages,
        "stream": False,
        "temperature": 0.1,
        "reasoning": {"enabled": False, "exclude": True},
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
        if reply.get("error"):
            code = reply["error"].get("code")
            raise api_error(int(code) if str(code).isdigit() else 502)
        choice = reply["choices"][0]
        if choice.get("finish_reason") == "length":
            raise ModelError("OpenRouter 返回的内容被截断，请缩小问题范围后重试。")
        text = choice["message"]["content"]
        if not isinstance(text, str) or not text.strip():
            raise ModelError("OpenRouter 未返回可用文本，请重新生成。")
    except HTTPError as error:
        raise api_error(error.code) from error
    except (URLError, TimeoutError, OSError) as error:
        raise ModelError("无法连接 OpenRouter，请检查网络后重试。") from error
    except (ValueError, TypeError, KeyError, IndexError, AttributeError) as error:
        raise ModelError("OpenRouter 返回的响应格式无效，请重新生成。") from error
    return {"content": text, "model": reply.get("model") or MODEL_ID, "request_id": reply.get("id")}
