/**
 * JLC SMT Cost Saver — EasyEDA Pro / JLCEDA Pro Extension Entrypoint
 * Registered menu callbacks in extension.json:
 *   - openCostSaverPanel
 *   - showAbout
 */

export function activate(_status, _arg) {
  // Extension initialized cleanly; panel opens on demand via headerMenus.
}

export async function openCostSaverPanel() {
  try {
    await eda.sys_IFrame.openIFrame(
      '/iframe/panel.html',
      980,
      700,
      'jlc_smt_cost_saver_panel',
      {
        title: '嘉立创 SMT 选料省钱助手 · JLC SMT Cost Saver v0.1',
        minimizeButton: true,
        maximizeButton: true,
        grayscaleMask: false,
      }
    );
  } catch (err) {
    if (eda && eda.sys_ToastMessage) {
      eda.sys_ToastMessage.showMessage(
        '打开 SMT 省钱面板失败: ' + String(err),
        'error'
      );
    }
  }
}

export async function showAbout() {
  const msg =
    '嘉立创 SMT 选料省钱助手 (JLC SMT Cost Saver v0.1.0)\n\n' +
    '• 读懂原理图网表与 PCB 正反面布局，全局求解经济型 / 标准型最优成本\n' +
    '• 绿灯（零降级基础库阻容）/ 黄灯（语境与引脚序核验）/ 蓝灯（直插改手焊 DNP）/ 红灯（高压、NTC、1% 精度、反向 LED、0 库存、C99 伪编号拦截）\n' +
    '• 费用估算仅供设计期降本参考，最终结算金额以嘉立创 SMT 官方计价页为准。\n\n' +
    '提示：若需在面板内实时拉取最新在线库存，请在“扩展管理器 -> 已安装”中勾选本扩展的“允许外部交互”。';
  if (eda && eda.sys_Dialog && eda.sys_Dialog.showInformationMessage) {
    eda.sys_Dialog.showInformationMessage(msg, '关于 嘉立创 SMT 选料省钱助手');
  } else if (eda && eda.sys_ToastMessage) {
    eda.sys_ToastMessage.showMessage(msg, 'info');
  }
}
