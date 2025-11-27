import time
import base64
import json
import re
from datetime import datetime
from openai import OpenAI
from playwright.sync_api import sync_playwright

# === 配置信息 ===
LM_STUDIO_URL = "http://192.168.71.10:1234/v1"
MODEL_ID = "qwen/qwen3-vl-30b"
API_KEY = "lm-studio"


class SmartBrowser:
    def __init__(self):
        self.playwright = None
        self.browser = None
        self.context = None
        self.current_page = None  # 核心变量：当前正在操控的页面
        self.client = OpenAI(base_url=LM_STUDIO_URL, api_key=API_KEY)

        self.current_plan = ""
        self.is_running = False
        self.user_instruction = None
        # 新增：存储当前屏幕上的元素列表，用于ID查坐标
        self.current_elements_list = []
        # 新增：持久化 UI 日志，防止页面刷新/切换后丢失
        self.ui_logs = []

        # 新增：登录等待标志
        self.is_waiting_for_login = False

    def start(self):
        """启动浏览器并初始化环境"""
        self.playwright = sync_playwright().start()

        # 1. 启动配置：强制指定窗口位置和大小，强制 1.0 缩放比
        self.browser = self.playwright.chromium.launch(
            headless=False,
            args=[
                "--window-size=1920,1080",
                "--window-position=0,0",
                "--force-device-scale-factor=1",
                "--disable-infobars"
            ]
        )

        # 2. 上下文配置
        self.context = self.browser.new_context(
            viewport={"width": 1920, "height": 1080},
            device_scale_factor=1,
        )

        # 核心修改：在Context级别暴露函数，所有页面通用
        self.context.expose_function("py_submit_instruction", self._handle_ui_instruction)

        # 新增：暴露登录完成回调
        self.context.expose_function("py_login_complete", self._handle_login_complete)

        # 核心修改：监听新页面创建事件（例如点击 target="_blank" 链接时）
        self.context.on("page", self._on_page_created)

        print(">>> AI浏览器自检成功")

        # 打开初始页面，这会触发 _on_page_created
        first_page = self.context.new_page()
        first_page.goto("https://www.baidu.com")

        # 确保初始页面设置正确
        if not self.current_page:
            self.current_page = first_page

    def stop(self):
        if self.browser:
            self.browser.close()
        if self.playwright:
            self.playwright.stop()

    # ================= 回调处理 =================

    def _handle_login_complete(self):
        """用户点击'已完成登录'按钮后的回调"""
        print(">>> 用户触发：登录已完成")
        self.is_waiting_for_login = False

    # ================= 多页面管理 =================

    def _on_page_created(self, page):
        """当有新页面/标签页打开时触发"""
        print(f"检测到新页面: {page}")
        # 等待加载，避免立即注入UI失败
        page.wait_for_load_state("domcontentloaded")

        # 自动切换关注点到新页面
        self.current_page = page

        # 注入UI
        self._ensure_ui_injected(page)

        # 监听关闭事件
        page.on("close", self._on_page_closed)

    def _on_page_closed(self, page):
        """当页面关闭时触发"""
        print(f"页面已关闭: {page}")
        # 如果关闭的是当前关注的页面，则切换到上下文中的最后一个页面
        if self.current_page == page:
            all_pages = self.context.pages
            valid_pages = [p for p in all_pages if not p.is_closed()]

            if valid_pages:
                self.current_page = valid_pages[-1]
                self.current_page.bring_to_front()
                print(f"切换回页面: {self.current_page.url}")
            else:
                print("所有页面已关闭")
                self.current_page = None

    # ================= UI 相关功能 =================

    def _handle_ui_instruction(self, instruction):
        print(f"收到UI指令: {instruction}")
        self.user_instruction = instruction

    def _ensure_ui_injected(self, page=None):
        """
        在指定页面注入控制面板 UI。
        如果不指定 page，则注入到 self.current_page
        """
        target_page = page if page else self.current_page
        if not target_page or target_page.is_closed():
            return

        # 性能优化：先简单检查是否存在
        try:
            is_injected = target_page.evaluate("!!document.getElementById('ai-agent-overlay')")
            if is_injected:
                return
        except Exception:
            return

            # 定义注入脚本，支持传入 historic_logs
        ui_script = """
        (historicLogs) => {
            if (document.getElementById('ai-agent-overlay')) return;

            const overlay = document.createElement('div');
            overlay.id = 'ai-agent-overlay';
            overlay.innerHTML = `
                <div style="font-family: sans-serif; padding: 10px; border-bottom: 1px solid #444;">
                    <strong style="color: #00ff9d;">🤖 AI Agent</strong>
                    <span id="ai-status" style="margin-left: 10px; font-size: 12px; color: #aaa;">[空闲]</span>
                    <div id="ai-details" style="font-size: 10px; color: #888; margin-top: 4px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">
                        Ready...
                    </div>
                </div>

                <!-- 登录等待区域 (默认隐藏) -->
                <div id="ai-login-area" style="display: none; padding: 10px; background: #5a3e00; border-bottom: 1px solid #444;">
                    <div style="color: #ffcc00; font-size: 12px; margin-bottom: 5px;">⚠️ 自动操作已暂停</div>
                    <div style="font-size: 11px; color: #ddd; margin-bottom: 8px;">请手动完成登录，然后点击下方按钮。</div>
                    <button onclick="window.notifyLoginComplete()" 
                        style="width: 100%; background: #ff9900; color: black; border: none; padding: 8px; cursor: pointer; font-weight: bold; border-radius: 4px;">
                        ✅ 我已完成登录
                    </button>
                </div>

                <div style="padding: 10px;">
                    <textarea id="ai-input" placeholder="输入指令 (例如: 搜索 iPhone16)..." rows="3" 
                        style="width: 100%; box-sizing: border-box; background: #333; color: white; border: 1px solid #555; padding: 5px; margin-bottom: 5px; resize: none;"></textarea>
                    <button id="ai-btn" onclick="window.submitTask()" 
                        style="width: 100%; background: #007bff; color: white; border: none; padding: 8px; cursor: pointer; font-weight: bold;">执行任务</button>
                </div>
                <div id="ai-logs" style="padding: 10px; font-size: 11px; color: #ccc; max-height: 150px; overflow-y: auto; border-top: 1px solid #444; background: #1e1e1e;">
                    <div>系统就绪...</div>
                </div>
            `;

            Object.assign(overlay.style, {
                position: 'fixed', top: '10px', right: '10px', width: '300px',
                backgroundColor: 'rgba(0, 0, 0, 0.85)', color: 'white',
                zIndex: '2147483647', borderRadius: '8px', boxShadow: '0 4px 15px rgba(0,0,0,0.5)',
                backdropFilter: 'blur(5px)', fontSize: '14px'
            });

            document.body.appendChild(overlay);

            // 填充历史日志
            const logDiv = document.getElementById('ai-logs');
            if (historicLogs && historicLogs.length > 0) {
                logDiv.innerHTML = ''; // 清空默认消息
                historicLogs.forEach(msg => {
                    const line = document.createElement('div');
                    line.innerText = '> ' + msg;
                    line.style.marginBottom = '2px';
                    logDiv.appendChild(line);
                });
                logDiv.scrollTop = logDiv.scrollHeight;
            }

            window.submitTask = () => {
                const input = document.getElementById('ai-input');
                const val = input.value.trim();
                if(val) {
                    window.py_submit_instruction(val);
                    input.value = '';
                    window.addLog("指令已发送: " + val);
                }
            };

            window.notifyLoginComplete = () => {
                window.py_login_complete();
                window.hideLoginWaiter();
                window.addLog("等待系统继续...");
            };

            window.showLoginWaiter = () => {
                const area = document.getElementById('ai-login-area');
                if(area) area.style.display = 'block';
            };

            window.hideLoginWaiter = () => {
                const area = document.getElementById('ai-login-area');
                if(area) area.style.display = 'none';
            };

            window.updateStatus = (status) => {
                const el = document.getElementById('ai-status');
                if(el) el.innerText = '[' + status + ']';
            };

            window.updateDetails = (details) => {
                const el = document.getElementById('ai-details');
                if(el) el.innerText = details;
            };

            window.addLog = (msg) => {
                const logDiv = document.getElementById('ai-logs');
                if(logDiv) {
                    const line = document.createElement('div');
                    line.innerText = '> ' + msg;
                    line.style.marginBottom = '2px';
                    logDiv.appendChild(line);
                    logDiv.scrollTop = logDiv.scrollHeight;
                }
            };
        }
        """
        try:
            # 注入时传入 Python 端的历史日志
            target_page.evaluate(ui_script, self.ui_logs)
        except Exception:
            pass

    def _ui_log(self, message):
        """记录日志：先存入内存，再尝试更新当前页面 UI"""
        print(f"[Log] {message}")
        self.ui_logs.append(message)  # 持久化存储

        if not self.current_page: return
        try:
            safe_msg = message.replace('"', '\\"').replace("'", "\\'").replace('\n', ' ')
            self.current_page.evaluate(f"if(window.addLog) window.addLog('{safe_msg}')")
        except:
            pass

    def _ui_status(self, status):
        """更新主状态 [空闲] / [思考中]"""
        if not self.current_page: return
        try:
            self.current_page.evaluate(f"if(window.updateStatus) window.updateStatus('{status}')")
        except:
            pass

    def _ui_details(self, details):
        """更新详细状态栏信息"""
        if not self.current_page: return
        try:
            safe_det = details.replace('"', '\\"').replace("'", "\\'").replace('\n', ' ')
            self.current_page.evaluate(f"if(window.updateDetails) window.updateDetails('{safe_det}')")
        except:
            pass

    def _draw_debug_dot(self, x, y):
        if not self.current_page: return
        """点击时的视觉反馈"""
        js = f"""
        () => {{
            const dot = document.createElement('div');
            dot.style.position = 'fixed';
            dot.style.left = '{x}px';
            dot.style.top = '{y}px';
            dot.style.width = '12px';
            dot.style.height = '12px';
            dot.style.backgroundColor = 'red';
            dot.style.border = '2px solid yellow';
            dot.style.borderRadius = '50%';
            dot.style.zIndex = '2147483647';
            dot.style.pointerEvents = 'none';
            dot.style.transform = 'translate(-50%, -50%)';
            document.body.appendChild(dot);
            setTimeout(() => dot.remove(), 2000);
        }}
        """
        try:
            self.current_page.evaluate(js)
        except:
            pass

    # ================= 核心：视觉标签与网格辅助系统 =================

    def _add_grid_overlay(self):
        """
        绘制 10x10 的网格线，帮助模型定位。
        坐标系统归一化为 0-1000。
        """
        if not self.current_page: return

        js = """
        () => {
            if (document.getElementById('ai-grid-overlay')) return;

            const overlay = document.createElement('div');
            overlay.id = 'ai-grid-overlay';
            Object.assign(overlay.style, {
                position: 'fixed', top: '0', left: '0', width: '100%', height: '100%',
                pointerEvents: 'none', zIndex: '2147483645', // 比 Marker 和 UI 低
                boxSizing: 'border-box'
            });
            document.body.appendChild(overlay);

            // 绘制 10x10 网格
            const w = window.innerWidth;
            const h = window.innerHeight;

            // 垂直线 (X轴刻度)
            for (let i = 1; i < 10; i++) {
                const line = document.createElement('div');
                Object.assign(line.style, {
                    position: 'absolute', left: `${i * 10}%`, top: '0', bottom: '0',
                    width: '1px', backgroundColor: 'rgba(255, 0, 0, 0.3)'
                });
                overlay.appendChild(line);

                // 标签
                const label = document.createElement('div');
                label.innerText = i * 100; // 0-1000 标度
                Object.assign(label.style, {
                    position: 'absolute', left: `${i * 10}%`, top: '5px',
                    color: 'red', fontSize: '10px', fontWeight: 'bold', paddingLeft: '2px'
                });
                overlay.appendChild(label);
            }

            // 水平线 (Y轴刻度)
            for (let i = 1; i < 10; i++) {
                const line = document.createElement('div');
                Object.assign(line.style, {
                    position: 'absolute', top: `${i * 10}%`, left: '0', right: '0',
                    height: '1px', backgroundColor: 'rgba(255, 0, 0, 0.3)'
                });
                overlay.appendChild(line);

                // 标签
                const label = document.createElement('div');
                label.innerText = i * 100;
                Object.assign(label.style, {
                    position: 'absolute', top: `${i * 10}%`, left: '5px',
                    color: 'red', fontSize: '10px', fontWeight: 'bold'
                });
                overlay.appendChild(label);
            }
        }
        """
        try:
            self.current_page.evaluate(js)
        except:
            pass

    def _remove_grid_overlay(self):
        if not self.current_page: return
        self.current_page.evaluate("const el = document.getElementById('ai-grid-overlay'); if(el) el.remove();")

    def _add_visual_markers(self, elements):
        if not self.current_page: return
        elements_json = json.dumps(elements, ensure_ascii=False)

        js = f"""
        (elements) => {{
            let container = document.getElementById('ai-visual-markers');
            if (!container) {{
                container = document.createElement('div');
                container.id = 'ai-visual-markers';
                container.style.position = 'fixed';
                container.style.top = '0';
                container.style.left = '0';
                container.style.width = '100%';
                container.style.height = '0';
                container.style.zIndex = '2147483646';
                document.body.appendChild(container);
            }}
            container.innerHTML = '';

            elements.forEach(el => {{
                const tag = document.createElement('div');
                tag.innerText = el.id;
                tag.style.position = 'fixed';
                tag.style.left = el.x + 'px'; 
                tag.style.top = Math.max(0, el.y - 15) + 'px'; 
                tag.style.backgroundColor = '#ffff00';
                tag.style.color = '#000000';
                tag.style.border = '1px solid #ff0000';
                tag.style.borderRadius = '4px';
                tag.style.padding = '1px 4px';
                tag.style.fontSize = '12px';
                tag.style.fontWeight = 'bold';
                tag.style.fontFamily = 'monospace';
                tag.style.zIndex = '2147483646';
                tag.style.boxShadow = '0 1px 2px rgba(0,0,0,0.5)';
                container.appendChild(tag);
            }});
        }}
        """
        self.current_page.evaluate(js, elements)

    def _remove_visual_markers(self):
        if not self.current_page: return
        self.current_page.evaluate("const el = document.getElementById('ai-visual-markers'); if(el) el.remove();")

    def get_interactive_elements(self):
        if not self.current_page: return []
        """获取可见元素信息 - 增强版（包含遮挡检测）"""
        js_script = """
        () => {
            const overlay = document.getElementById('ai-agent-overlay');
            const elements = document.querySelectorAll('a, button, input, textarea, select, [role="button"], [onclick]');
            const items = [];

            elements.forEach((el, index) => {
                if (overlay && overlay.contains(el)) return;

                const rect = el.getBoundingClientRect();
                const centerX = rect.left + rect.width / 2;
                const centerY = rect.top + rect.height / 2;

                if (centerX < 0 || centerY < 0 || 
                    centerX > window.innerWidth || centerY > window.innerHeight) {
                    return;
                }

                const style = window.getComputedStyle(el);
                if (rect.width < 5 || rect.height < 5 || 
                    style.display === 'none' || 
                    style.visibility === 'hidden' || 
                    parseFloat(style.opacity) === 0) {
                    return;
                }

                const topEl = document.elementFromPoint(centerX, centerY);
                if (!topEl) return;

                if (topEl !== el && !el.contains(topEl) && !topEl.contains(el)) {
                    return; 
                }

                let text = el.innerText || el.value || el.placeholder || el.ariaLabel || "";
                text = text.slice(0, 50).replace(/\\s+/g, ' ').trim();

                if (!text && el.tagName !== 'INPUT' && el.tagName !== 'TEXTAREA') return;

                items.push({
                    tag: el.tagName.toLowerCase(),
                    text: text,
                    x: Math.round(rect.x),
                    y: Math.round(rect.y),
                    center_x: Math.round(centerX),
                    center_y: Math.round(centerY)
                });
            });
            return items;
        }
        """
        raw_items = self.current_page.evaluate(js_script)

        final_items = []
        for idx, item in enumerate(raw_items[:50]):  # 依然限制50个防止过多
            item['id'] = idx + 1
            final_items.append(item)

        return final_items

    def get_screenshot_base64(self):
        if not self.current_page: return ""
        # 隐藏控制台 UI
        self.current_page.evaluate(
            "const el = document.getElementById('ai-agent-overlay'); if(el) el.style.opacity = '0';")
        time.sleep(0.1)

        screenshot_bytes = self.current_page.screenshot()

        # 恢复显示
        self.current_page.evaluate(
            "const el = document.getElementById('ai-agent-overlay'); if(el) el.style.opacity = '1';")
        return base64.b64encode(screenshot_bytes).decode('utf-8')

    def generate_initial_plan(self, user_instruction):
        """步骤1: 生成大纲"""
        self._ui_status("生成计划中...")
        self._ui_details("正在拆解任务...")
        # 修改Prompt: 强调在信息不确定时包含搜索验证步骤
        system_prompt = """
        你是一个浏览器操作专家（当前时间：{current_time}）。你的训练数据截止于2024年10月，对之后的信息完全未知。
        当任务涉及价格、新闻、股票、天气、体育赛事、商品参数等实时数据时，请考虑通过网页获取最新信息。
        拆解用户指令为多个简短的具体步骤，直接输出步骤，不要废话。
        """

        try:
            response = self.client.chat.completions.create(
                model=MODEL_ID,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"用户指令: {user_instruction}"}
                ],
                temperature=0.7
            )
            plan = response.choices[0].message.content
            self.current_plan = plan
            self._ui_log(f"任务大纲:\n{plan}")
            return plan
        except Exception as e:
            self._ui_log(f"生成计划失败: {str(e)}")
            return "逐步操作"

    def execute_action_command(self, action_str):
        """
        核心修复：执行动作并返回执行结果（成功或失败的原因）
        返回: (is_done, feedback_message)
        """
        if not self.current_page:
            return False, "错误: 无活动页面"

        self._ui_log(f"执行: {action_str}")
        self._ui_status("动作执行")
        self._ui_details(f"Action: {action_str}")

        feedback = "执行成功"
        is_done = False

        try:
            # === 新增: 登录等待指令 ===
            if action_str.startswith("WAIT_FOR_LOGIN"):
                self._ui_log("⚠️ 遇到登录页面，暂停自动操作...")
                self._ui_status("等待登录")
                self._ui_details("Wait for user login...")

                # 唤起前端按钮
                try:
                    self.current_page.evaluate("if(window.showLoginWaiter) window.showLoginWaiter()")
                except:
                    pass

                # 进入阻塞循环，等待用户点击按钮
                self.is_waiting_for_login = True
                while self.is_waiting_for_login:
                    try:
                        # 保持心跳，防止假死，同时允许 Playwright 处理内部事件
                        self.current_page.wait_for_timeout(500)
                    except:
                        # 页面可能被关闭
                        self.is_waiting_for_login = False
                        return False, "页面已关闭，登录中断"

                # 用户点击完成后
                self._ui_log("用户表示登录已完成，恢复操作")
                return False, "用户已完成登录，请检查当前页面状态并继续后续操作。"

            # === 1. INPUT 指令 ===
            elif action_str.startswith("INPUT"):
                id_match = re.search(r'INPUT\((\d+)', action_str)
                text_match = re.search(r'["\'](.+?)["\']', action_str.split(',', 1)[-1] if ',' in action_str else "")

                if id_match and text_match:
                    target_id = int(id_match.group(1))
                    text = text_match.group(1)
                    target_el = next((el for el in self.current_elements_list if el['id'] == target_id), None)

                    if target_el:
                        x, y = target_el['center_x'], target_el['center_y']
                        self._ui_log(f"输入 ID {target_id} -> '{text}'")
                        self._draw_debug_dot(x, y)
                        self.current_page.mouse.click(x, y)
                        time.sleep(0.5)
                        self.current_page.keyboard.type(text)
                        feedback = f"已在 ID {target_id} 输入 '{text}'"
                    else:
                        msg = f"错误: 找不到 ID {target_id} (可能ID已过期或不存在)"
                        self._ui_log(msg)
                        return False, msg  # 明确返回错误信息
                else:
                    return False, "指令格式错误: INPUT 参数解析失败"

            # === 2. CLICK_ID 指令 ===
            elif action_str.startswith("CLICK_ID"):
                nums = re.findall(r"\d+", action_str)
                if nums:
                    target_id = int(nums[0])
                    target_el = next((el for el in self.current_elements_list if el['id'] == target_id), None)

                    if target_el:
                        x, y = target_el['center_x'], target_el['center_y']
                        self._ui_log(f"点击 ID {target_id}")
                        self._draw_debug_dot(x, y)
                        time.sleep(1.0)
                        self.current_page.mouse.click(x, y)
                        feedback = f"已点击 ID {target_id} (文本: {target_el['text']})"
                    else:
                        msg = f"错误: 找不到 ID {target_id} (建议尝试 CLICK(x,y) 视觉点击)"
                        self._ui_log(msg)
                        return False, msg  # 明确返回错误信息

            # === 3. CLICK(x, y) 指令 ===
            elif action_str.startswith("CLICK("):
                coords = re.findall(r"\d+", action_str)
                if len(coords) >= 2:
                    norm_x, norm_y = int(coords[0]), int(coords[1])
                    real_x = int(norm_x / 1000 * 1920)
                    real_y = int(norm_y / 1000 * 1080)

                    self._ui_log(f"视觉点击({norm_x},{norm_y})")
                    self._draw_debug_dot(real_x, real_y)
                    time.sleep(1.0)
                    self.current_page.mouse.click(real_x, real_y)
                    feedback = f"已点击坐标 ({real_x}, {real_y})"

            # === 其他指令 ===
            elif action_str.startswith("TYPE"):
                match = re.search(r'TYPE\((["\'])(.+?)\1\)', action_str)
                if match:
                    text = match.group(2)
                    self.current_page.keyboard.type(text)
                    feedback = f"已输入文本: {text}"

            elif action_str.startswith("PRESS"):
                match = re.search(r'PRESS\("(.+?)"\)', action_str)
                if match:
                    key = match.group(1)
                    self.current_page.keyboard.press(key)
                    feedback = f"已按键: {key}"

            elif action_str.startswith("SCROLL"):
                coords = re.findall(r"-?\d+", action_str)
                if len(coords) >= 2:
                    self.current_page.mouse.wheel(int(coords[0]), int(coords[1]))
                    feedback = "页面已滚动"

            elif action_str.startswith("REFRESH"):
                self.current_page.reload()
                self._ensure_ui_injected()
                feedback = "页面已刷新"

            elif action_str.startswith("GO_BACK"):
                self.current_page.go_back()
                self._ensure_ui_injected()
                feedback = "已后退"

            elif action_str.startswith("GO_FORWARD"):
                self.current_page.go_forward()
                self._ensure_ui_injected()
                feedback = "已前进"

            elif action_str.startswith("GOTO"):
                match = re.search(r'GOTO\((["\']?)(.*?)\1\)', action_str)
                if match:
                    url = match.group(2).strip()
                    if url and not url.startswith("http"):
                        url = "https://" + url
                    self._ui_log(f"跳转: {url}")
                    try:
                        self.current_page.goto(url)
                        self._ensure_ui_injected()
                        feedback = f"已跳转至 {url}"
                    except Exception as nav_err:
                        feedback = f"跳转失败: {nav_err}"

            elif action_str.startswith("CLOSE_TAB"):
                self.current_page.close()
                time.sleep(1)
                feedback = "已关闭标签页"

            elif action_str.startswith("DONE"):
                is_done = True
                feedback = "任务标记为完成"

            # 这里不需要额外的 wait，因为 run_agent_task 循环中已经增加了 wait
            # time.sleep(2.0)

        except Exception as e:
            feedback = f"执行出错: {str(e)}"
            self._ui_log(feedback)

        return is_done, feedback

    def run_main_loop(self):
        print("等待 UI 输入指令...")
        while True:
            # 这里的 sleep 很重要，避免死循环占用过多 CPU
            if self.current_page:
                self.current_page.wait_for_timeout(100)
            else:
                time.sleep(0.1)

            # 确保当前关注的页面有 UI
            if self.current_page and not self.current_page.is_closed():
                self._ensure_ui_injected(self.current_page)

            if self.user_instruction:
                instruction = self.user_instruction
                self.user_instruction = None
                self.run_agent_task(instruction)

    def run_agent_task(self, instruction):
        self._ui_log(f">>> 新任务: {instruction}")
        self.generate_initial_plan(instruction)

        task_history = []
        step_count = 0
        max_steps = 20

        while step_count < max_steps:
            if not self.current_page or self.current_page.is_closed():
                print("错误: 目标页面已关闭")
                break

            step_count += 1
            self._ensure_ui_injected()
            self._ui_status(f"步骤 {step_count}/{max_steps}")
            self._ui_details(f"URL: {self.current_page.url[:40]}...")  # 显示当前URL

            # 1. 获取元素
            elements = self.get_interactive_elements()
            self.current_elements_list = elements

            # 2. 屏幕打标 + 视觉网格 (Grid Overlay)
            # 先画网格，再画数字标签
            self._add_grid_overlay()
            self._add_visual_markers(elements)

            # 3. 截图
            b64_img = self.get_screenshot_base64()

            # 4. 清除辅助层
            self._remove_visual_markers()
            self._remove_grid_overlay()

            # 5. 构造 Prompt
            simple_elements = [{"id": el['id'], "text": el['text']} for el in elements]
            elements_prompt = json.dumps(simple_elements, ensure_ascii=False)
            history_text = "\n".join(task_history) if task_history else "无 (这是第一步)"

            current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            system_msg = f"""
            你是一个严谨的浏览器操作Agent（当前真实时间：{current_time}）。你的知识截止于2024年10月，对2025年及之后的信息完全未知。

            【核心规则】
            1. ID操作优先：截图元素上有黄色【数字ID】，请优先使用 CLICK_ID(id) 操作。
            2. 视觉兜底：如果找不到ID，请使用 CLICK(x, y) 指令。
               - 注意：截图上覆盖了【红色网格】。
               - 左上角为(0,0)，右下角为(1000,1000)。
               - 每一格代表 100 单位。请根据网格估算目标中心的【归一化坐标】(x, y)。
            3. 批量规划：为了提高效率，你可以一次输出1-3个动作，例如：先输入，再点击。但不要设计包含打开新网页的多步操作。
            4. 登录检测：如果你发现页面要求登录，请输出 `WAIT_FOR_LOGIN()`。

            【输出格式】(必须严格遵守)
            THOUGHT: 简短分析当前状态。
            ### ACTIONS:
            指令1
            指令2 (可选，最多3个)
            指令3 (可选，最多3个)
            SUMMARY: 一句话总结。

            【可用指令】
            - INPUT(id, "text")    : 在指定ID的输入框中输入文本 (推荐，会自动点击)
            - CLICK_ID(id)         : 点击ID
            - CLICK(x, y)          : 点击坐标 (必须是0-1000的归一化坐标)
            - WAIT_FOR_LOGIN()     : 暂停程序等待用户操作
            - PRESS("Enter")       : 按键
            - SCROLL(0, 500)       : 滚动
            - GOTO("url")          : 跳转网址
            - REFRESH()            : 刷新
            - GO_BACK()            : 后退
            - CLOSE_TAB()          : 关闭当前标签页
            - DONE()               : 结束任务
            """

            user_msg = f"""
            任务: {instruction}
            计划: {self.current_plan}

            === 历史记忆 (来自你之前的 Summary) ===
            {history_text}

            === 当前状态 ===
            当前页面URL: {self.current_page.url}
            可见元素: {elements_prompt}

            请看图决策下一步。
            """

            try:
                response = self.client.chat.completions.create(
                    model=MODEL_ID,
                    messages=[
                        {"role": "system", "content": system_msg},
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": user_msg},
                                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_img}"}}
                            ]
                        }
                    ],
                    max_tokens=300
                )

                content = response.choices[0].message.content
                print(f"[Model] {content}")

                thought = ""
                actions = []
                summary = ""

                # 增强解析逻辑: 支持提取多行Action
                lines = content.split('\n')
                is_collecting_actions = False

                for line in lines:
                    line = line.strip()
                    if not line: continue

                    if line.startswith("THOUGHT:"):
                        thought = line.replace("THOUGHT:", "").strip()
                    elif line.startswith("### ACTIONS:"):
                        is_collecting_actions = True
                        continue
                    elif line.startswith("### ACTION:"):  # 兼容旧格式
                        parts = line.split("### ACTION:")
                        if len(parts) > 1:
                            actions.append(parts[1].strip())
                    elif line.startswith("SUMMARY:"):
                        is_collecting_actions = False
                        summary = line.replace("SUMMARY:", "").strip()
                    elif is_collecting_actions:
                        # 在 ACTIONS 块内的行，只要非空都被视为指令
                        actions.append(line)

                # 兜底：如果没有标准块，尝试扫描所有行寻找裸指令
                if not actions:
                    valid_cmds = ["INPUT", "CLICK", "TYPE", "PRESS", "SCROLL", "GOTO", "REFRESH", "GO_BACK",
                                  "GO_FORWARD", "CLOSE_TAB", "DONE", "WAIT_FOR_LOGIN"]
                    for line in lines:
                        line = line.strip()
                        for cmd in valid_cmds:
                            if line.startswith(cmd):
                                actions.append(line)
                                break
                        if len(actions) >= 3: break  # 限制最多抓取3个裸指令

                # 限制一次最多执行3步
                actions = actions[:3]

                if actions:
                    for i, action_line in enumerate(actions):
                        # 执行动作
                        is_done, exec_feedback = self.execute_action_command(action_line)

                        # 记录历史
                        history_msg = f"Step {step_count}-{i + 1}: Action={action_line} | Result={exec_feedback}"
                        if summary and i == len(actions) - 1:  # 仅在最后一步带上 Summary
                            history_msg += f" | Mem: {summary}"
                        task_history.append(history_msg)

                        # 如果任务完成，或者动作执行失败（例如要求登录），则中断当前动作序列
                        if is_done:
                            self._ui_log("✅ 任务完成")
                            self._ui_status("完成")
                            self._ui_details("Done")
                            break

                        if "错误" in exec_feedback or "中断" in exec_feedback:
                            break

                        # 多步操作之间的延迟 (1秒)
                        if i < len(actions) - 1:
                            time.sleep(1.0)

                    if is_done: break

                else:
                    self._ui_log("⚠️ 模型未输出有效指令")

            except Exception as e:
                self._ui_log(f"错误: {str(e)}")
                break

        if step_count >= max_steps:
            self._ui_status("超时")
        else:
            self._ui_status("空闲")
        self._ui_details("等待指令...")


if __name__ == "__main__":
    browser = SmartBrowser()
    try:
        browser.start()
        browser.run_main_loop()
    except KeyboardInterrupt:
        pass
    finally:
        browser.stop()