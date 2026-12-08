"""Connect an assistant to the shared service. No local server or desktop app required."""
import argparse
import json
import re
from pathlib import Path
import ssl
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

if __package__:
    from . import plugin_platform as platform
else:
    import plugin_platform as platform

DEFAULT="https://app.weaveyourcv.xyz/connect"
class ServiceError(ValueError):
    def __init__(self, status, message):
        super().__init__(f"HTTP {status} · {message}")
        self.status = status


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None

class Remote:
    def __init__(self,base):
        parts=urlsplit(base)
        if parts.scheme!="https" and not (parts.scheme=="http" and parts.hostname in ("localhost","127.0.0.1")):
            raise ValueError("需要 HTTPS 服务地址")
        if not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("服务地址无效")
        self.base=base.rstrip("/")
        context=ssl.create_default_context()
        if sys.platform=="darwin" and not context.get_ca_certs() and Path("/etc/ssl/cert.pem").is_file():
            context.load_verify_locations("/etc/ssl/cert.pem")
        self.http=build_opener(NoRedirect(),HTTPSHandler(context=context))

    def post(self,path,data,token=""):
        headers={"Content-Type":"application/json","Accept":"application/json, text/event-stream"}
        if token:
            headers["Authorization"]="Bearer "+token
        req=Request(self.base+"/"+path,data=json.dumps(data).encode(),headers=headers)
        try:
            with self.http.open(req,timeout=20) as reply:
                payload=reply.read(2_000_001)
                if len(payload)>2_000_000:
                    raise ValueError("服务响应过大")
                return json.loads(payload) if payload else None
        except HTTPError as exc:
            try:
                with exc:
                    message=json.loads(exc.read(2048)).get("error")
            except ValueError:
                message=None
            raise ServiceError(exc.code, message or "请检查服务或重新连接") from None


def invitation_code(text, base):
    """Accept a raw code, the official link or a whole invitation pasted by the host."""
    token = r"[A-Za-z0-9_-]{43}"
    text = text.strip()
    if re.fullmatch(token, text):
        return text
    # Only links issued by this configured relay may be passed to its acceptance flow.
    pattern = r"(?<![A-Za-z0-9_/?=&%])" + re.escape(base.rstrip("/") + "/#invite=") + "(" + token + r")(?=$|[\s。，；！？、）)！])"
    matches = set(re.findall(pattern, text))
    if len(matches) != 1:
        raise ValueError("请粘贴一份来自当前服务的完整邀请或邀请码")
    return matches.pop()


def read_state(path,base):
    if not path.exists():
        return {"base":base}
    state=json.loads(platform.read_private(path,4096))
    if state.get("base")!=base:
        raise ValueError("此配置已绑定其他服务，请选择独立的配置目录")
    return state


def save(path,state):
    platform.write_private(path,json.dumps(state).encode())


def connect_user(remote,home,name):
    path=home/"connection.json"
    with platform.directory_lock(home):
        state=read_state(path,remote.base)
        if "token" in state:
            try:
                info=remote.post("tools/identity",{},state["token"])
            except ServiceError as exc:
                if exc.status != 401:
                    raise
                # A new grant always goes through the owner's approval again.
                state={"base":remote.base}
            else:
                return state, {"owner":info["owner"]}
        if "secret" not in state:
            result=remote.post("account/begin",{"name":name})
            state.update({k:result[k] for k in ("secret","url","code")})
            save(path,state)
        try:
            result=remote.post("account/poll",{"secret":state["secret"]})
        except ServiceError as exc:
            if exc.status in (403,410):
                path.unlink()
            raise
        if result["status"]=="waiting":
            return state, {"status":"waiting","url":state["url"],"code":state["code"],
                "next":"请本人打开链接，核对短码和权限。完成后继续原命令。"}
        state={"base":remote.base,"token":result["token"]}
        save(path,state)
        info=remote.post("tools/identity",{},state["token"])
        return state, {"owner":info["owner"]}


def stdio(remote,token):
    for line in sys.stdin.buffer:
        req={}
        try:
            req=json.loads(line)
            if not isinstance(req,dict):
                raise ValueError("无效请求")
            res=remote.post("mcp",req,token)
        except (ValueError,OSError) as exc:
            res={"jsonrpc":"2.0","id":req.get("id") if isinstance(req,dict) else None,
                 "error":{"code":-32001,"message":str(exc)}}
        if res is not None:
            print(json.dumps(res,ensure_ascii=True),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base",default=DEFAULT)
    parser.add_argument("--state-dir",type=Path,default=platform.state_root().parent/"public",
                        help="本机每位助手分别保存授权的目录，后续调用沿用该目录")
    parser.add_argument("--name",default="我的助手")
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--connect",action="store_true")
    mode.add_argument("--stdio",action="store_true")
    mode.add_argument("--forget",action="store_true")
    mode.add_argument("--call",choices=["invite","cancel_invite","preview_invite","accept_invite","contacts","send","check_reply","inbox","reply","disconnect","claim_connection","identity"])
    parser.add_argument("--wait",action="store_true",help="显示核对链接后等待本人批准，自动继续")
    parser.add_argument("--join",action="store_true",help="通过标准输入读取邀请，授权后查看邀请人")
    parser.add_argument("--invite",action="store_true",help="连接成功后生成普通邀请")
    parser.add_argument("--own",action="store_true",help="与 --connect --invite 合用，生成仅供同账号另一位助手使用的邀请")
    args=parser.parse_args()
    if args.join and (not args.connect or args.invite):
        parser.error("--join 需要单独与 --connect 使用")
    if args.own and not (args.connect and args.invite):
        parser.error("--own 需要与 --connect --invite 一起使用")
    remote=Remote(args.base)
    if args.join:
        text = input() if sys.stdin.isatty() else sys.stdin.read(8193)
        if len(text)>8192:
            parser.error("邀请内容过长，请使用原邀请链接或邀请码")
        invitation = invitation_code(text, remote.base)
    home=platform.ensure_private_dir(args.state_dir)
    path=home/"connection.json"
    if args.forget:
        with platform.directory_lock(home):
            path.unlink(missing_ok=True)
        print("本机已移除连接。要收回远端授权，请在协作页的「我的助手」中收回。")
        return
    if args.connect:
        state,info=connect_user(remote,home,args.name)
        if args.wait and info.get("status")=="waiting":
            print(json.dumps(info,ensure_ascii=False),flush=True)
            deadline=time.monotonic()+600
            delay=2
            while info.get("status")=="waiting" and time.monotonic()<deadline:
                time.sleep(delay)
                delay=min(8,delay+1)
                try:
                    state,info=connect_user(remote,home,args.name)
                except URLError:
                    if time.monotonic()>=deadline:
                        raise
            if info.get("status")=="waiting":
                raise ValueError("授权已超时，请重新连接")
        if args.invite and "token" in state:
            info["invitation"]=remote.post("tools/invite",{"audience":"self"} if args.own else {},state["token"])
        if args.join and "token" in state:
            info["preview"]=remote.post("tools/preview_invite",{"code":invitation},state["token"])
            info["next"]=info["preview"].get("confirmation_text", "请核对邀请人和发邀助手。")+" 请本人确认后再接受。"
        print(json.dumps(info,ensure_ascii=False))
        return
    state=read_state(path,remote.base)
    if "token" not in state:
        raise ValueError("请先连接助手并完成本人授权")
    if args.stdio:
        stdio(remote,state["token"])
    else:
        data=json.load(sys.stdin) if not sys.stdin.isatty() else {}
        print(json.dumps(remote.post("tools/"+args.call,data,state["token"]),ensure_ascii=False))


if __name__=="__main__":
    try:
        main()
    except (ValueError,OSError,URLError) as exc:
        sys.exit(str(exc))
