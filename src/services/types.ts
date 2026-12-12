export interface ApiResult<T> {
  code: number;
  msg: string;
  data: T;
}

export interface AuthSession {
  backendBaseUrl?: string;
  id: number;
  username: string;
  token: string;
  refreshToken: string;
  /** 后端若返回账户类型，用于与封面选择的角色一起决定桌面端功能可见性 */
  role?: string;
}

export interface LoginParams {
  username: string;
  password: string;
  baseUrl?: string;
}

export interface EmailRegisterParams {
  email: string;
  verifyCode: string;
  username: string;
  password: string;
  institutionId?: number;
  baseUrl?: string;
}

export interface UsernameRegisterParams {
  username: string;
  password: string;
  baseUrl?: string;
}

export interface MiTrainingRecord {
  id: number;
  userId: number;
  name: string;
  bdfUrl: string;
  remark?: string | null;
  createTime: string;
}

export interface MiModelRecord {
  id: number;
  userId: number;
  trainingRecordId: number;
  name: string;
  modelUrl: string;
  remark?: string | null;
  createTime: string;
}

export interface EnsureMiModelResult {
  localModelDir: string;
  source: string;
  modelRecord: MiModelRecord | null;
  trainingRecord: MiTrainingRecord | null;
}

export interface EnsureMiModelParams {
  userId: number;
  baseUrl?: string;
  authToken?: string;
}
