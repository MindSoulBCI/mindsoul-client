import {NINE, ATC22, MOTOR32} from './mi-workbench.js';

const TEXT = 'Fp1 Fp2 AFz F7 F3 Fz F4 F8 FT7 FC3 FCz FC4 FT8 T7 C3 Cz C4 T8 TP7 CP3 CP4 TP8 P7 P3 Pz P4 P8 PO3 PO4 O1 Oz O2'.split(' ');
const FACED = 'Fp1 Fp2 Fz F3 F4 F7 F8 FC1 FC2 FC5 FC6 Cz C3 C4 T7 T8 CP1 CP2 CP5 CP6 Pz P3 P4 P7 P8 PO3 PO4 Oz O1 O2'.split(' ');
export const IMAGE32_REAL = TEXT.filter(name => name !== 'Fz');
const AFZ_FALLBACKS = ['Fpz', 'AF3', 'AF4', 'Fz', 'F3', 'F4'];

export function image32InputChannels(labels, fallbackLabels = labels) {
 if (!missingChannels(labels, ['AFz']).length) return IMAGE32_REAL;
 const fallback = AFZ_FALLBACKS.find(name => !missingChannels(fallbackLabels, [name]).length);
 return fallback ? [...new Set(IMAGE32_REAL.map(name => name === 'AFz' ? fallback : name))] : IMAGE32_REAL;
}

const contracts = [
 ['图像 ATMS32（Fz 为模型占位）', IMAGE32_REAL],
 ['文字模型', TEXT],
 ['情绪 FACED', FACED],
 ['MI 9 通道', NINE.split(',')],
 ['MI ATCNet 22 通道', ATC22.split(',')],
 ['MI Motor32 / V26', MOTOR32.split(',')],
 ['MI 个体 LDA 默认', ['C3', 'Cz', 'C4']],
 ['SSVEP 默认', ['O1', 'Oz', 'O2']],
];

export function missingChannels(labels, required) {
 const positions = new Set(labels.map(label => String(label).trim().toUpperCase()));
 return required.filter(name => !positions.has(name.toUpperCase()));
}

export function modelChannelCoverage(labels) {
 if (!labels?.length) return [];
 return contracts.map(([model, required]) => ({model, required:required.length,
   missing:missingChannels(labels, required)})).map(row => (
    row.model === contracts[0][0] && row.missing.length === 1 && row.missing[0] === 'AFz' &&
    !missingChannels(labels, image32InputChannels(labels)).length
     ? {...row, note:'缺 AFz，识别时可自动使用有效的前额导联代入'}
     : row
   )).concat([
  {model:'图像重建 63 通道', required:63, note:labels.length===63?'数量吻合，仍需核对模型通道顺序':'当前有效 EEG 为 '+labels.length+' 导，数量不符'},
  {model:'专注力 V1', required:1, note:'可选单个有效导联，跨设备效果需实测'},
  {model:'EEG → fMRI', required:32, note:'文件接口，需 32 导 EDF，电极兼容性由模型端确认'},
 ]);
}
