/**
 * 前端的体检指标即时判读（后端 nutrition_rules.py 的轻量副本）。
 *
 * 为什么要复制一份到前端：
 * 用户在体检录入页每改一个数字，如果都发请求问后端"这算不算高"，
 * 一次录入十几个字段就是十几次请求，而且输入过程中大量状态是"半填完"的，
 * 算出来的结果本身就是噪音。本地算，零延迟、零请求。
 *
 * 注意职责边界：
 *   这里只做「阈值判定」用于即时反馈，是"提示"性质。
 *   真正的营养目标计算（BMR/TDEE/热量缺口/禁忌清单）仍然只在后端做，
 *   而且存库的分析结果以后端为准。前端这份永远不能作为决策依据。
 *
 * ⚠️ 维护约定：后端 nutrition_rules.py 里的切点如果改了，这里必须同步改，
 *    否则会出现"页面上说正常、保存后说异常"的割裂感。
 */

export interface LocalFlag {
  key: string
  label: string
  value: any
  level: 'normal' | 'warn' | 'danger'
  desc: string
}

/** 空腹血糖 mmol/L */
function checkFasting(v: number): [string, string] {
  if (v < 3.9) return ['warn', `偏低（${v}），注意规律进餐`]
  if (v < 6.1) return ['normal', `正常（${v}）`]
  if (v < 7.0) return ['warn', `空腹血糖受损（${v}），属糖尿病前期`]
  return ['danger', `偏高（${v}，≥7.0 达诊断切点）`]
}

/** 餐后 2h 血糖 */
function checkPostprandial(v: number): [string, string] {
  if (v < 7.8) return ['normal', `正常（${v}）`]
  if (v < 11.1) return ['warn', `糖耐量受损（${v}）`]
  return ['danger', `明显偏高（${v}）`]
}

/** 总胆固醇 */
function checkTotalChol(v: number): [string, string] {
  if (v < 5.2) return ['normal', `合适（${v}）`]
  if (v < 6.2) return ['warn', `边缘升高（${v}）`]
  return ['danger', `升高（${v}，≥6.2）`]
}

/** 甘油三酯 */
function checkTrig(v: number): [string, string] {
  if (v < 1.7) return ['normal', `合适（${v}）`]
  if (v < 2.3) return ['warn', `边缘升高（${v}）`]
  return ['danger', `升高（${v}，≥2.3）`]
}

/** 血压：收缩压/舒张压取更严重的那个 */
function checkBp(s: number, d: number): [string, string] {
  if (s >= 140 || d >= 90) return ['danger', `高血压范围（${s}/${d}）`]
  if (s >= 120 || d >= 80) return ['warn', `正常高值（${s}/${d}）`]
  return ['normal', `正常（${s}/${d}）`]
}

/** 尿酸：男女切点不同 */
function checkUric(v: number, gender?: string | null): [string, string] {
  const limit = gender === 'female' ? 360 : 420
  if (v < limit) return ['normal', `正常（${v}）`]
  if (v < limit + 80) return ['warn', `轻度升高（${v}）`]
  return ['danger', `明显升高（${v}）`]
}

/** 肝功 */
function checkLiver(alt?: number | null, ast?: number | null): [string, string] {
  const vals = [alt, ast].filter((x): x is number => x !== null && x !== undefined)
  if (vals.length === 0) return ['normal', '未录入']
  const max = Math.max(...vals)
  if (max > 120) return ['danger', `明显升高（ALT ${alt ?? '-'} / AST ${ast ?? '-'}）`]
  if (max > 40) return ['warn', `轻度升高（ALT ${alt ?? '-'} / AST ${ast ?? '-'}）`]
  return ['normal', `正常`]
}

/** 血红蛋白 */
function checkHb(v: number, gender?: string | null): [string, string] {
  const low = gender === 'female' ? 115 : 130
  if (v < low) return ['warn', `偏低（${v}），提示贫血可能`]
  return ['normal', `正常（${v}）`]
}

function bmiLevel(bmi: number): string {
  if (bmi < 18.5) return '偏瘦'
  if (bmi < 24) return '正常'
  if (bmi < 28) return '超重'
  return '肥胖'
}

/**
 * 主函数：给定体检值和用户资料，返回判定出的异常项。
 * 只返回非 normal 的项，因为界面上只显示需要关注的。
 */
export function analyzeHealthLocal(
  report: Record<string, any>,
  user: { gender?: string | null; age?: number | null; height_cm?: number | null; weight_kg?: number | null },
): { risk_flags: LocalFlag[]; risk_level: string } {
  const flags: LocalFlag[] = []
  const push = (key: string, label: string, value: any, r: [string, string]) => {
    flags.push({ key, label, value, level: r[0] as any, desc: r[1] })
  }

  if (report.fasting_glucose != null) push('fasting_glucose', '空腹血糖', report.fasting_glucose, checkFasting(report.fasting_glucose))
  if (report.postprandial_glucose != null) push('postprandial_glucose', '餐后血糖', report.postprandial_glucose, checkPostprandial(report.postprandial_glucose))
  if (report.total_cholesterol != null) push('total_cholesterol', '总胆固醇', report.total_cholesterol, checkTotalChol(report.total_cholesterol))
  if (report.triglycerides != null) push('triglycerides', '甘油三酯', report.triglycerides, checkTrig(report.triglycerides))

  if (report.hdl_cholesterol != null) {
    const v = report.hdl_cholesterol
    push('hdl_cholesterol', '高密度脂蛋白', v, v >= 1.0 ? ['normal', `正常（${v}）`] : ['warn', `偏低（${v}）`])
  }
  if (report.ldl_cholesterol != null) {
    const v = report.ldl_cholesterol
    push('ldl_cholesterol', '低密度脂蛋白', v,
      v < 3.4 ? ['normal', `合适（${v}）`] : v < 4.1 ? ['warn', `边缘升高（${v}）`] : ['danger', `升高（${v}）`])
  }

  if (report.systolic_bp && report.diastolic_bp) {
    push('blood_pressure', '血压', `${report.systolic_bp}/${report.diastolic_bp}`,
      checkBp(report.systolic_bp, report.diastolic_bp))
  }

  if (report.uric_acid != null) push('uric_acid', '尿酸', report.uric_acid, checkUric(report.uric_acid, user.gender))
  if (report.alt != null || report.ast != null) push('liver', '肝功能', `ALT ${report.alt ?? '-'} / AST ${report.ast ?? '-'}`, checkLiver(report.alt, report.ast))
  if (report.hemoglobin != null) push('hemoglobin', '血红蛋白', report.hemoglobin, checkHb(report.hemoglobin, user.gender))

  if (user.height_cm && user.weight_kg) {
    const h = user.height_cm / 100
    const bmi = Math.round((user.weight_kg / (h * h)) * 10) / 10
    push('bmi', 'BMI', bmi, bmi >= 18.5 && bmi < 24 ? ['normal', `${bmi}（正常）`] : ['warn', `${bmi}（${bmiLevel(bmi)}）`])
  }

  const danger = flags.filter(f => f.level === 'danger').length
  const warn = flags.filter(f => f.level === 'warn').length
  const risk_level = danger >= 1 ? 'high' : warn >= 2 ? 'medium' : 'low'

  return { risk_flags: flags, risk_level }
}
