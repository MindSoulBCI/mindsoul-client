// Boruien spatial layout follows the supplied WEEGO32-D manufacturer screenshot.
// AFz/FCz labels confirmed by the operator; legacy AF2/FC2 are not silently remapped.
const BORUIEN = {
  FP1:[161,60],FP2:[279,60],AFZ:[220,99],
  F7:[63,132],F3:[141,147],FZ:[220,150],F4:[300,147],F8:[376,132],
  FT7:[36,189],FC3:[129,198],FCZ:[220,198],FC4:[310,198],FT8:[403,189],
  T7:[28,250],C3:[124,250],CZ:[220,250],C4:[316,250],T8:[412,250],
  TP7:[37,311],CP3:[129,301],CP4:[310,301],TP8:[403,311],
  P7:[72,363],P3:[141,353],PZ:[220,343],P4:[300,353],P8:[368,363],
  A1:[48,397],A2:[392,397],O1:[161,421],OZ:[220,431],O2:[279,421],
};
const NEURACLE = {
  FP1:[165,60],FP2:[275,60],F7:[90,132],F3:[151,150],FZ:[220,150],F4:[289,150],F8:[350,132],
  FC5:[108,195],FC1:[178,201],FC2:[262,201],FC6:[332,195],
  A1:[18,250],T7:[60,250],C3:[140,250],CZ:[220,250],C4:[300,250],T8:[380,250],A2:[422,250],
  CP5:[108,302],CP1:[178,298],CP2:[262,298],CP6:[332,302],
  P7:[90,360],P3:[151,344],PZ:[220,344],P4:[289,344],P8:[350,360],
  PO3:[165,396],PO4:[275,396],O1:[165,438],OZ:[220,446],O2:[275,438],
};
export const HUIREN = {...NEURACLE,FPZ:[220,48],AF3:[175,105],AFZ:[220,105],AF4:[265,105],FCZ:[220,201],CPZ:[220,298],POZ:[220,396],FC3:[140,201],FC4:[300,201],CP3:[140,298],CP4:[300,298],FT7:[38,191],FT8:[402,191],TP7:[38,307],TP8:[402,307],PO7:[110,402],PO8:[330,402]}; // EEGPro's documented 32-channel 10-20 positions; no Boruien A1/A2 remapping.
function positions(profile) { return profile === 'huiren_eegpro32' ? HUIREN : ['neuracle_w3_parrot32','neuracle_neusenw'].includes(profile) ? NEURACLE : BORUIEN; }
export function contactMapNodes(channels, profile = 'boruien_eeg32pro', includeMissing = false) {
  const map = positions(profile);
  const nodes = channels.filter(c => map[c.channel.toUpperCase()]).map(c => ({...c, present:true,
    x:map[c.channel.toUpperCase()][0], y:map[c.channel.toUpperCase()][1]}));
  if (includeMissing) {
    const present=new Set(channels.map(c=>c.channel.toUpperCase()));
    for (const [channel,[x,y]] of Object.entries(map)) if(!present.has(channel))
      nodes.push({channel:profile==='huiren_eegpro32'?channel.replace(/^FP/,'Fp').replace(/Z$/,'z'):channel,x,y,level:'unknown',required:false,present:false});
  }
  return nodes;
}
export function contactUnmapped(channels, profile = 'boruien_eeg32pro') {
  const map = positions(profile);
  return channels.filter(c => !map[c.channel.toUpperCase()] && !['REF','GND'].includes(c.channel.toUpperCase()));
}
export function contactIsReady(summary, updatedAt, now, active) {
  return Boolean(summary?.passed && (active || (updatedAt > 0 && now - updatedAt <= 15000)));
}
export function contactAllUnknown(summary) {
  return Boolean(summary?.total > 0 && summary.unknown === summary.total);
}
export function contactReadMessage(summary, diagnostics, stableReadings = 0) {
  if (summary?.passed) return '已通过';
  if (contactAllUnknown(summary)) {
    const reasons = { empty_return:'厂家接口返回空数据', channel_names_unmatched:'厂家返回的通道名与当前配置不匹配', values_unrecognized:'厂家返回值无法识别为接触等级' };
    return (reasons[diagnostics?.reason] || '未获得可识别的电极接触结果') + '；已停止自动检测。请导出原始检测结果，或仅测试实时连接。';
  }
  if (summary?.requiredPoor) return `关注通道有 ${summary.requiredPoor} 个红色，请调整电极接触后重新检测`;
  if (summary?.requiredUnknown) return `关注通道有 ${summary.requiredUnknown} 个未知，尚不能确认接触质量`;
  if (summary?.sdkAggregateUnresolved) return '峰峰值可识别，但厂家仍报告失败且缺少逐通道判定；请导出原始检测结果核对';
  return `关注通道绿/黄，等待连续三次稳定检测（${stableReadings}/3）`;
}
