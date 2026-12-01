"""
Web channel — the original WebSocket transport, now a thin kernel consumer.

The wire protocol is unchanged since v3: the same 15 kernel event types, the
same order, the same error messages — plus one web-synthesized frame,
"turn_end" (#58), emitted whenever a kernel event stream runs to completion
(see _send_turn_end below), and an optional web-side ``code`` on the error
frame ("session_busy", #59) so the page can tell a seat conflict from other
errors. The channel only translates: browser messages in → kernel calls,
kernel events out → WebSocket JSON frames. Everything lesson-related lives
in app/core/kernel.py.
"""
import asyncio
import base64

from fastapi import WebSocket, WebSocketDisconnect

from .. import config
from ..core import events
from ..core.kernel import ConversationKernel, UnitLanguageUnsupported
from ..core.session_registry import StudentSessionBusy, registry
from ..logging_config import log as logger


class ConnectionManager:
    def __init__(self):
        self.active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)
        logger.info(f"[CONN] Connected. Total: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
        logger.info(f"[CONN] Disconnected. Total: {len(self.active_connections)}")


manager = ConnectionManager()


def log(module: str, msg: str):
    logger.info(f"[{module}] {msg}")


async def _send(websocket: WebSocket, ev: dict):
    await websocket.send_json(ev)


async def _send_turn_end(websocket: WebSocket):
    """#58 回合闭合信号：内核事件流跑完（含带内 error 后正常收尾）＝教师回合
    真结束，此刻本回合全部 tts_audio 已按 WS 保序发出。前端解禁红钮的判据是
    「turn_end 已到 且 播放队列排空」合取——旧闸「队列暂时排空即解禁」在逐句
    流式下会被句间生成空隙骗过。信号由 web 通道自行合成，内核与其余通道零波及。"""
    await _send(websocket, {"type": "turn_end"})


async def handle_websocket(websocket: WebSocket):
    """Main WebSocket handler."""
    await manager.connect(websocket)

    kernel: ConversationKernel | None = None
    student_id = ""
    try:
        # Wait for student selection
        init_msg = await asyncio.wait_for(websocket.receive_json(), timeout=30)
        student_id = init_msg.get("student_id", "")
        kernel = ConversationKernel()

        if not student_id:
            await _send(websocket, events.error("No student_id"))
            await websocket.close()
            return

        # Load student profile (and resolve this student's teacher)
        try:
            student_info_ev = kernel.load_student(student_id)
        except Exception:
            await _send(websocket, events.error(f"Student '{student_id}' not found"))
            await websocket.close()
            return
        # 会话注册表：一个学生同时只能有一节进行中的课 —— 无论从哪个通道
        # 进来（本进程内存表 + 跨进程文件锁，见 core/session_registry.py）。
        try:
            registry.register(student_id, kernel)
        except StudentSessionBusy:
            # #59：带 code 让前端把「占位冲突」与其他错误区分开——前端据此转入
            # 「上一节正在结算，稍候自动重进」的礼貌重试，而不是无差别 3s 重连
            # 每撞一次刷一张错误卡。服务端分不清「上一节垂死结算中」与「真在
            # 别处上课」（注册表跨进程只见文件锁），文案把两种可能都说清。
            await _send(websocket, {
                **events.error(
                    "这位学生的上一节课还在结算，或者正在别的窗口/通道上课。"
                    "本页会自动重试进入；如果确实在别处上课，请先在那边「下课」。"),
                "code": "session_busy",
            })
            await websocket.close()
            return
        await _send(websocket, student_info_ev)

        # Wait for begin_session from frontend (lesson carries textbook/unit)
        log("CONN", "Waiting for begin_session...")
        begin_msg = await asyncio.wait_for(websocket.receive_json(), timeout=60)
        if begin_msg.get("type") != "begin_session":
            await _send(websocket, events.error("Expected begin_session"))
            await websocket.close()
            return

        try:
            async for ev in kernel.begin(
                textbook=begin_msg.get("textbook", ""),
                unit_id=begin_msg.get("unit_id", ""),
                mode=begin_msg.get("mode", "lesson"),  # "lesson" or "free"
                teacher_id=begin_msg.get("teacher_id", ""),
                style=begin_msg.get("style", ""),
                # #62 11.2 陪聊语言（两位码；仅 free 模式消费）
                language=begin_msg.get("language", ""),
            ):
                await _send(websocket, ev)
        except UnitLanguageUnsupported as e:
            # #54 开课闸（D-E 第一道）：语言失配拒开课。带 code 的 error 帧
            # 让前端把这条人话与其它握手错误区分开；课从未开始（内核
            # state=failed），与 "Unit not found" 同路径正常关闭——修完配置
            # 重选单元即可，不保持半死的连接。
            await _send(websocket, {**events.error(str(e)),
                                    "code": "tts_language_unsupported"})
            await websocket.close()
            return
        await _send_turn_end(websocket)   # 问候回合闭合（#58）
        if kernel.state == "failed":
            await websocket.close()
            return

        # Main loop — anything that is not audio/end_session (e.g. the
        # frontend's 30s 'ping') is silently ignored, same as v3. 每一轮
        # 转写→回复的整条流水线在 per-student 的 single-flight 闸内跑：
        # 同学生从别的连接/通道并发发来的消息在这里按序排队。
        while True:
            msg = await websocket.receive_json()

            if msg.get("type") == "audio":
                audio_data = base64.b64decode(msg.get("data", ""))
                async with registry.turn(student_id):
                    async for ev in kernel.submit_audio(audio_data):
                        await _send(websocket, ev)
                    await _send_turn_end(websocket)   # 回合闭合（#58）

            elif msg.get("type") == "end_session":
                async with registry.turn(student_id):
                    async for ev in kernel.end_session():
                        await _send(websocket, ev)
                    await _send_turn_end(websocket)   # 结算流闭合（#58，幂等无害）
                break

    except WebSocketDisconnect:
        log("CONN", "Client disconnected unexpectedly")
    except asyncio.TimeoutError:
        log("CONN", "Connection timeout")
    except Exception as e:
        log("CONN", f"Error: {e}")
    finally:
        if kernel is not None:
            try:
                # 先 close（断线结算/评估仍在写档案），后 release（释放
                # 会话占用）——顺序反了会让新课和结算并发写同一份进度。
                # #59：close 套硬超时。断线评估是无总超时的 LLM 调用，拥塞时
                # 可达分钟级，期间同学生刷新重进必撞 BUSY（假占用）。超时即
                # 放弃这份评估并释放占位：进度已由 finalize_lesson 同步落盘，
                # 取消只落在 LLM await 上、撕不开 json.dump；wait_for 抛出前
                # 已等 close 完全退出，不会留下后台写入者与新课并发。
                await asyncio.wait_for(
                    kernel.close(),
                    timeout=config.DISCONNECT_SETTLE_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                log("SESSION", "Disconnect settle timed out after "
                               f"{config.DISCONNECT_SETTLE_TIMEOUT_SECONDS:.0f}s "
                               "— evaluation abandoned, seat released (#59)")
            except Exception as e:
                log("SESSION", f"Disconnect save failed: {e}")
            finally:
                registry.release(student_id, kernel)
        manager.disconnect(websocket)
