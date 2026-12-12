export function boruienDefaults(labels) {
  return {protocolMode:'tcp108',listenHost:'0.0.0.0',amplifierIP:'',syncIP:'',tcpPort:5001,udpPort:8080,
    samplingRate:2000,channelCount:32,channelLabels:labels,eegByteOrder:'big',sequenceByteOrder:'big',
    adcEncoding:'signed',adcReferenceVolts:5,adcGain:24,syncEnabled:true,connectTimeout:30,captureRaw:true};
}
export function applyBoruienPreset(settings,preset) {
  if(preset==='sdk_compat') return {...boruienDefaults(settings.channelLabels),protocolMode:'sdk_compat'};
  return {...settings,protocolMode:'tcp108',eegByteOrder:preset==='little'?'little':'big',sequenceByteOrder:preset==='little'?'little':'big',adcEncoding:'signed'};
}
