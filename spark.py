"""Client for the official Spark Lite HTTP API."""
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from glm import ModelError

MODEL_ID = "lite"
MODEL_NAME = "Spark Lite"
API_URL = "https://spark-api-open.xf-yun.com/v1/chat/completions"


def provider_error(data, status):
    error = data.get("error", {})
    code = str(error.get("code", data.get("code", ""))) if isinstance(error, dict) else ""
    if not code.isascii() or not code.isdecimal() or len(code) > 8:
        code = None
    if code == "11200":
        return ModelError("讯飞返回 11200 授权错误。请在讯飞控制台开通 Spark Lite，并填写该应用「HTTP 服务接口认证信息」中的 APIPassword。", 403, code)
    if status in {401, 403}:
        return ModelError("讯飞拒绝访问。请检查 Spark Lite 凭据及服务授权。", status, code)
    if status == 429:
        return ModelError("Spark Lite 接口当前限流，请稍后重试。", 429, code)
    return ModelError(f"Spark Lite 请求失败（HTTP {status}）。", 502, code)


def complete(key, messages, max_tokens=4096):
    # The Lite HTTP route accepts user prompts. Keep the SQL rules in that turn.
    content = "\n\n".join(message["content"] for message in messages)
    request_messages = [{"role": "user", "content": content}]
    request = Request(
        API_URL,
        json.dumps({
            "model": MODEL_ID, "messages": request_messages, "stream": False,
            "max_tokens": min(max_tokens, 4096), "temperature": 0.1,
        }, ensure_ascii=False).encode("utf-8"),
        {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=45) as response:
            reply = json.load(response)
        if reply.get("error") or reply.get("code") not in {None, 0, "0"}:
            raise provider_error(reply, 200)
        choice = reply["choices"][0]
        if choice.get("finish_reason") == "length":
            raise ModelError("Spark Lite 返回的内容被截断，请缩小查询范围。")
        content = choice["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise ModelError("Spark Lite 未返回可用文本，请调整问题后重试。")
    except HTTPError as error:
        try:
            with error:
                details = json.loads(error.read(8192))
        except (ValueError, TypeError, OSError):
            details = {}
        raise provider_error(details if isinstance(details, dict) else {}, error.code) from error
    except (URLError, TimeoutError, OSError) as error:
        raise ModelError("无法连接讯飞 Spark Lite 接口，请检查网络后重试。") from error
    except (ValueError, TypeError, KeyError, IndexError, AttributeError) as error:
        raise ModelError("Spark Lite 返回的响应格式无效，请重试。") from error
    return {
        "content": content, "model": reply.get("model") or MODEL_ID,
        "request_id": reply.get("request_id") or reply.get("id"), "messages": request_messages,
    }
