"""Pywebview workbench and JavaScript bridge for Task 8."""

from __future__ import annotations

from typing import Any, Callable

from frontcraft.core.wizard import SixStepWizard, WizardStateError
from frontcraft.harness.factory import create_harness


WORKBENCH_HTML = r'''<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>FrontCraft-xs 工作台</title>
  <style>
    :root { color-scheme: dark; font-family: "Microsoft YaHei", system-ui, sans-serif; background: #101827; color: #e5e7eb; }
    * { box-sizing: border-box; }
    body { margin: 0; min-height: 100vh; display: grid; grid-template-rows: auto 1fr auto; }
    header { display: flex; gap: 20px; align-items: center; padding: 14px 24px; background: #172033; border-bottom: 1px solid #2c3a53; }
    header h1 { font-size: 18px; margin: 0; color: #fff; }
    .header-status { margin-left: auto; display: flex; gap: 16px; color: #b9c6d9; font-size: 13px; }
    .layout { min-height: 0; display: grid; grid-template-columns: 230px minmax(0, 1fr); }
    aside { padding: 20px 14px; background: #121b2b; border-right: 1px solid #2c3a53; }
    aside h2 { font-size: 12px; letter-spacing: .08em; text-transform: uppercase; color: #8da2bf; margin: 14px 10px 8px; }
    .nav-link { display: block; border: 0; width: 100%; text-align: left; padding: 10px; margin: 2px 0; color: #d8e1ef; background: transparent; border-radius: 6px; }
    .nav-link.active { background: #223252; color: #fff; }
    main { overflow: auto; padding: 28px; }
    .stepper { display: grid; grid-template-columns: repeat(6, minmax(110px, 1fr)); gap: 10px; margin: 0 0 22px; }
    .step { padding: 10px; border: 1px solid #384761; border-radius: 8px; color: #9db0c9; font-size: 13px; }
    .step.complete { border-color: #23a77a; color: #86e0bd; }
    .step.current { border-color: #5b9dff; background: #1b2d4d; color: #fff; }
    .panel { max-width: 960px; background: #172033; border: 1px solid #2c3a53; border-radius: 10px; padding: 22px; }
    .panel h2 { margin-top: 0; }
    .form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
    label { display: grid; gap: 6px; color: #c7d3e3; font-size: 14px; }
    textarea, input { width: 100%; padding: 10px; color: #f3f4f6; background: #0d1523; border: 1px solid #42516b; border-radius: 6px; font: inherit; }
    textarea { min-height: 104px; resize: vertical; }
    .full { grid-column: 1 / -1; }
    button { margin-top: 18px; padding: 10px 15px; border: 0; border-radius: 6px; color: #fff; background: #2563eb; font: inherit; cursor: pointer; }
    button.secondary { background: #334155; margin-left: 8px; }
    button.warning { background: #b45309; }
    .confirmation { margin: 16px 0; padding: 12px; border-left: 4px solid #f59e0b; background: #3a2b13; color: #fde68a; }
    .route-note { padding: 12px; border-radius: 6px; background: #0d1523; color: #aebed3; }
    .hidden { display: none; }
    footer { padding: 12px 24px; background: #0c1320; border-top: 1px solid #2c3a53; }
    #status-log { max-height: 130px; overflow: auto; padding-left: 18px; margin: 8px 0 0; color: #afc1d8; font-size: 13px; }
    #status-log li { margin: 4px 0; }
    details { margin-top: 10px; padding: 10px; background: #121b2b; border-radius: 6px; color: #b7c8df; }
    .muted { color: #9db0c9; }
    @media (max-width: 900px) { .layout { grid-template-columns: 1fr; } aside { display: none; } .stepper { grid-template-columns: repeat(2, 1fr); } .form-grid { grid-template-columns: 1fr; } }
  </style>
</head>
<body>
  <header>
    <h1>FrontCraft-xs · 项目工作台</h1>
    <div class="header-status">
      <span id="project-name">项目：A 流程 mock</span>
      <span id="harness-status">dsh：连接中</span>
      <span id="task-status">任务：等待输入</span>
    </div>
  </header>
  <div class="layout">
    <aside aria-label="项目导航">
      <h2>项目</h2>
      <button class="nav-link active" type="button">A 流程 mock 工作台</button>
      <h2>工作区</h2>
      <button class="nav-link" type="button">任务历史（占位）</button>
      <button class="nav-link" type="button">偏好设置（占位）</button>
      <button class="nav-link" type="button">兼容检测（占位）</button>
    </aside>
    <main>
      <nav class="stepper" aria-label="六步向导" id="wizard-steps"></nav>
      <section class="panel" aria-live="polite">
        <h2 id="panel-title">输入与需求</h2>
        <p id="panel-intro" class="muted">Task 8 只模拟 A 流程：提供接口文档后，按既有硬编码路由进入向导。</p>
        <div id="route-note" class="route-note">尚未提交输入。</div>
        <div id="input-form" class="form-grid">
          <label class="full">接口文档（文件 / 粘贴 / URL 的内容或标识）
            <textarea id="api-doc" placeholder="粘贴 OpenAPI、Postman 或 Markdown 接口文档"></textarea>
          </label>
          <label>页面需求（可选，Task 8 会提示 B 流程占位）
            <textarea id="page-requirement" placeholder="例如：订单列表页"></textarea>
          </label>
          <label>已有代码目录（可选，Task 8 会提示 C 流程占位）
            <input id="existing-code" placeholder="D:/repo">
          </label>
          <label class="full">修改需求（配合已有代码）
            <textarea id="modification-request" placeholder="例如：新增筛选条件"></textarea>
          </label>
          <div class="full"><button id="submit-inputs" type="button">识别流程并继续</button></div>
        </div>
        <div id="action-panel" class="hidden"></div>
      </section>
    </main>
  </div>
  <footer>
    <strong>实时状态日志</strong>
    <ul id="status-log"></ul>
    <details id="thought-process-placeholder">
      <summary>过程摘要（折叠占位）</summary>
      <p id="thought-process-text">Task 8 只提供显示占位，不执行或展示模型思维过程。</p>
    </details>
  </footer>
  <script>
    const STEP_ACTIONS = {
      2: ['确认接口输入', 'confirm_input'],
      3: ['完成生成代码 mock', 'complete_generation'],
      4: ['完成评审 mock', 'complete_review'],
      5: ['完成基础测试 mock', 'complete_basic_tests'],
      6: ['请求最终打包确认', 'request_delivery_package']
    };
    let workbenchState = null;
    function apiCall(name, ...args) {
      return window.pywebview.api[name](...args).then(result => {
        if (!result.ok) { alert(result.error); }
        render(result.state);
      });
    }
    function render(state) {
      workbenchState = state;
      document.getElementById('harness-status').textContent = 'dsh：' + (state.harness.healthy ? 'mock 已连接' : '不可用');
      document.getElementById('task-status').textContent = '任务：' + (state.completed ? 'Task 8 向导已完成' : state.current_step_label);
      document.getElementById('wizard-steps').innerHTML = state.steps.map(step => '<div class="step ' + step.status + '">' + step.id + '. ' + step.label + '</div>').join('');
      const route = state.route;
      document.getElementById('route-note').textContent = route ? '路由：' + route.flow + ' · ' + route.notes : '尚未提交输入。';
      document.getElementById('thought-process-text').textContent = state.thought_process_placeholder;
      document.getElementById('status-log').innerHTML = state.logs.map(log => '<li>[' + log.category + '] ' + log.message + '</li>').join('');
      document.getElementById('input-form').classList.toggle('hidden', state.current_step !== 1);
      renderActions(state);
    }
    function renderActions(state) {
      const panel = document.getElementById('action-panel');
      panel.classList.remove('hidden');
      if (state.current_step === 1) { panel.classList.add('hidden'); panel.innerHTML = ''; return; }
      const pending = state.pending_confirmation;
      if (pending === 'input_confirmation') {
        panel.innerHTML = '<div class="confirmation">强制确认点：请核对接口输入与路由，再继续。</div><button type="button" onclick="apiCall(\'confirm_input\')">确认输入</button>';
      } else if (pending === 'real_api_testing') {
        panel.innerHTML = '<div class="confirmation">强制确认点：真实 API 测试可能访问外部服务。</div><button class="warning" type="button" onclick="apiCall(\'confirm_real_api_testing\')">确认开启真实 API</button><button class="secondary" type="button" onclick="apiCall(\'cancel_real_api_testing\')">继续使用 mock</button>';
      } else if (pending === 'final_package') {
        panel.innerHTML = '<div class="confirmation">强制确认点：请确认最终交付包操作。Task 8 不会实际创建 zip。</div><button type="button" onclick="apiCall(\'confirm_delivery_package\')">确认最终打包</button>';
      } else if (state.completed) {
        panel.innerHTML = '<p>六步向导骨架已完整走通。实际解析、生成、测试与打包由 Task 9 联调。</p>';
      } else if (state.current_step === 5) {
        panel.innerHTML = '<p>基础测试默认使用 mock。开启真实 API 前必须人工确认。</p><button type="button" onclick="apiCall(\'complete_basic_tests\')">完成 mock 测试</button><button class="warning" type="button" onclick="apiCall(\'request_real_api_testing\')">开启真实 API 测试</button>';
      } else {
        const action = STEP_ACTIONS[state.current_step];
        panel.innerHTML = '<button type="button" onclick="apiCall(\'' + action[1] + '\')">' + action[0] + '</button>';
      }
    }
    document.getElementById('submit-inputs').addEventListener('click', () => apiCall(
      'submit_inputs',
      document.getElementById('api-doc').value,
      document.getElementById('page-requirement').value,
      document.getElementById('existing-code').value,
      document.getElementById('modification-request').value
    ));
    window.addEventListener('pywebviewready', () => window.pywebview.api.get_state().then(render));
  </script>
</body>
</html>'''


class WorkbenchApi:
    """Small pywebview bridge that exposes only UI state-machine commands."""

    def __init__(self, wizard: SixStepWizard | None = None) -> None:
        self.wizard = wizard or SixStepWizard(create_harness(backend="fake"))

    def close(self) -> None:
        """Release the harness when the desktop window shuts down."""
        self.wizard.close()

    def get_state(self) -> dict[str, Any]:
        return self.wizard.snapshot()

    def submit_inputs(self, api_doc: str = "", page_requirement: str = "", existing_code: str = "", modification_request: str = "") -> dict[str, Any]:
        return self._command(self.wizard.submit_inputs, api_doc=api_doc, page_requirement=page_requirement, existing_code=existing_code, modification_request=modification_request)

    def confirm_input(self) -> dict[str, Any]:
        return self._command(self.wizard.confirm_input)

    def complete_generation(self) -> dict[str, Any]:
        return self._command(self.wizard.complete_generation)

    def complete_review(self) -> dict[str, Any]:
        return self._command(self.wizard.complete_review)

    def request_real_api_testing(self) -> dict[str, Any]:
        return self._command(self.wizard.request_real_api_testing)

    def confirm_real_api_testing(self) -> dict[str, Any]:
        return self._command(self.wizard.confirm_real_api_testing)

    def cancel_real_api_testing(self) -> dict[str, Any]:
        return self._command(self.wizard.cancel_real_api_testing)

    def complete_basic_tests(self) -> dict[str, Any]:
        return self._command(self.wizard.complete_basic_tests)

    def request_delivery_package(self) -> dict[str, Any]:
        return self._command(self.wizard.request_delivery_package)

    def confirm_delivery_package(self) -> dict[str, Any]:
        return self._command(self.wizard.confirm_delivery_package)

    def _command(self, command: Callable[..., Any], *args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            command(*args, **kwargs)
        except WizardStateError as exc:
            return {"ok": False, "error": str(exc), "state": self.get_state()}
        return {"ok": True, "state": self.get_state()}


__all__ = ["WorkbenchApi", "WORKBENCH_HTML"]
