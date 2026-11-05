import { invoke } from '@tauri-apps/api/core';

export interface UploadedLogFile {
  filePath: string;
  url: string;
}

export interface UploadedLogFilesResult {
  coreLog: UploadedLogFile;
  pythonLog: UploadedLogFile;
}

export async function uploadLogFiles(): Promise<UploadedLogFilesResult> {
  return invoke<UploadedLogFilesResult>('upload_log_files');
}
