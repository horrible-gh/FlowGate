// The voice catalog the voice specs answer with: two services (whisper.cpp with a default model, sherpa-onnx with a
// realtime model) and the model terms the catalog reports.
export const CATALOG = {
  ok: true,
  services: [
    { id: 'whisper.cpp', name: 'whisper.cpp', version: '1.8.2', license: 'MIT', installed: true, available: true, unavailable_reason: null,
      models: [
        { id: 'small', name: 'small', size_bytes: 487601967, installed: true, realtime: false, is_default: true, available: true, unavailable_reason: null, languages: ['ko'] },
        { id: 'base', name: 'base', size_bytes: 147951465, installed: false, realtime: false, is_default: false, available: true, unavailable_reason: null },
      ] },
    { id: 'sherpa-onnx', name: 'sherpa-onnx', version: '1.12.20', license: 'Apache-2.0', installed: true, available: true, unavailable_reason: null,
      models: [{ id: 'zipformer-en-20m', name: 'Streaming Zipformer English 20M', size_bytes: 127887156, installed: true, realtime: true, is_default: false, available: true }] },
  ],
}
