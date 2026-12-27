/**
 * JLC SMT Cost Saver — EasyEDA Pro / JLCEDA Pro Extension Entrypoint
 * Packaged in official EasyEDA Pro IIFE format (`var edaEsbuildExportName = ...`).
 * Registered menu callbacks in extension.json:
 *   - openCostSaverPanel
 *   - showAbout
 */
var edaEsbuildExportName = (() => {
  var __defProp = Object.defineProperty;
  var __export = (target, all) => {
    for (var name in all) {
      __defProp(target, name, { get: all[name], enumerable: true });
    }
  };

  var src_exports = {};
  __export(src_exports, {
    activate: () => activate,
    openCostSaverPanel: () => openCostSaverPanel,
    showAbout: () => showAbout,
  });

  function activate(_status, _arg) {
    // Extension initialized cleanly; panel opens on demand via headerMenus.
  }

  async function openCostSaverPanel() {
    try {
      await eda.sys_IFrame.openIFrame(
        '/iframe/panel.html',
        980,
        700,
        'jlc_smt_cost_saver_panel'
      );
    } catch (err) {
      try {
        if (eda && eda.sys_Dialog && eda.sys_Dialog.showInformationMessage) {
          eda.sys_Dialog.showInformationMessage(
            '打开 SMT 省钱面板失败：\n' + String(err),
            'SMT 省钱助手',
            '知道了'
          );
        } else if (eda && eda.sys_ToastMessage) {
          eda.sys_ToastMessage.showMessage('打开 SMT 省钱面板失败: ' + String(err), 'error');
        }
      } catch (_e2) {}
    }
  }

  async function showAbout() {
    var msg =
      'SMT 省钱助手 (JLC SMT Cost Saver v0.2.0)\n' +
      '内置计价规则：jlc-cn-calibrated-202612（已按国内官网 PDF 实测校准，支持 ≥2 片任意片数）\n\n' +
      '• 读懂原理图网表与 PCB 正反面布局，不改板即可并列对比「只贴顶层 / 只贴底层 / 双面全贴」与经济型/标准型成本\n' +
      '• 内置「AI 电路研判」入口（支持 11 家全球模型厂商 BYOK 直连与免 Key 复制网表诊断包），基于局部网表自动研判冲突电阻、缺 C 编选型与背面翻面，并经实库候选白名单审计后一键采纳写回\n' +
      '• 在线、半离线与纯离线模式下均可直接使用（内置 108 颗实库校验快照，支持联网实时查库）。\n\n' +
      '声明：预估价仅供设计期降本参考，最终结算金额以嘉立创 SMT 官方下单页为准。';
    try {
      if (eda && eda.sys_Dialog && eda.sys_Dialog.showInformationMessage) {
        eda.sys_Dialog.showInformationMessage(msg, '关于 SMT 省钱助手', '知道了');
      } else if (eda && eda.sys_ToastMessage) {
        eda.sys_ToastMessage.showMessage(msg, 'info');
      }
    } catch (_e) {}
  }

  return src_exports;
})();
