import axios from "axios";

const http = axios.create({
  baseURL: "/api/v1",
  timeout: 10000,
});

// 请求拦截：自动附带 Bearer token（平台 / 租户管理端点需鉴权）
http.interceptors.request.use((config) => {
  const token = localStorage.getItem("access_token");
  if (token) {
    config.headers = config.headers || {};
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

// 统一错误解析：覆盖 FastAPI 全部 4xx 形态（字符串 / {message} / 422 数组）
export function extractError(e: any): string {
  const detail = e?.response?.data?.detail;
  if (!detail) return e?.message || "操作失败";
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const msgs = detail
      .map((d: any) => {
        const field = Array.isArray(d?.loc) ? d.loc.slice(1).join(".") : "";
        return field ? `${field}: ${d.msg}` : d.msg;
      })
      .filter(Boolean);
    return msgs.length ? msgs.join("；") : "请求参数错误";
  }
  if (detail && typeof detail === "object" && detail.message) return detail.message;
  return "操作失败";
}

// 响应拦截：把后端 4xx 规范化为 e.userMessage，所有页面统一消费
http.interceptors.response.use(
  (r) => r,
  (error) => {
    error.userMessage = extractError(error);
    return Promise.reject(error);
  }
);

export const cloudApi = {
  // 统一登录：自动识别平台 / 租户账号
  unifiedLogin(email: string, password: string) {
    return http.post("/auth/unified-login", { email, password });
  },

  login(email: string, password: string) {
    return http.post("/auth/login", { email, password });
  },

  register(email: string, password: string, display_name: string) {
    return http.post("/auth/register", { email, password, display_name });
  },

  refresh(refreshToken: string) {
    return http.post("/auth/refresh", { refresh_token: refreshToken });
  },

  getMe(token: string) {
    return http.get("/auth/me", {
      headers: { Authorization: `Bearer ${token}` },
    });
  },

  getPublicKey() {
    return http.get("/auth/public-key");
  },

  // ── 平台账号管理（需平台 JWT）──
  listPlatformUsers() {
    return http.get("/platform/users");
  },

  createPlatformUser(payload: {
    email: string;
    password: string;
    display_name: string;
    role: string;
    phone?: string;
  }) {
    return http.post("/platform/users", payload);
  },

  updatePlatformUser(id: string, payload: { is_active?: boolean; display_name?: string; role?: string }) {
    return http.patch(`/platform/users/${id}`, payload);
  },

  // ── 超管看板运营统计 ──
  stats() {
    return http.get("/platform/stats");
  },

  // ── 自助改密（平台 / 租户通用）──
  changePassword(old_password: string, new_password: string) {
    return http.post("/auth/change-password", { old_password, new_password });
  },

  // ── 超管重置任意账号密码（按邮箱：平台账号优先，其次租户账号）──
  resetPassword(email: string, new_password: string) {
    return http.post("/platform/password-reset", { email, new_password });
  },

  // ── 租户自助中心（需租户管理 JWT）──
  tenantMe() {
    return http.get("/platform/tenant/me");
  },

  tenantTickets() {
    return http.get("/platform/tenant/tickets");
  },

  // ── License 工单（平台角色：销售/运营/超管）──
  listTickets(params?: { status_filter?: string; tenant_id?: string }) {
    return http.get("/platform/tickets", { params });
  },

  createTicket(payload: {
    tenant_id: string;
    tenant_name?: string;
    product: string;
    ticket_type?: string;
    tier?: string;
    seats?: number;
    deploy_mode?: string;
    domain?: string;
    requested_expires_at?: string;
    remarks?: string;
  }) {
    return http.post("/platform/tickets", payload);
  },

  approveTicket(ticket_id: string, remarks?: string) {
    return http.post(`/platform/tickets/${ticket_id}/approve`, { remarks });
  },

  rejectTicket(ticket_id: string, remarks: string) {
    return http.post(`/platform/tickets/${ticket_id}/reject`, { remarks });
  },

  issueLicenseKey(ticket_id: string) {
    return http.post(`/platform/tickets/${ticket_id}/license-key`);
  },

  // 只读取回已签发的 key（不会重签）
  getLicenseKey(ticket_id: string) {
    return http.get(`/platform/tickets/${ticket_id}/license-key`);
  },

  renewLicense(payload: { tenant_id: string; product: string; new_expires_at: string; remarks?: string }) {
    return http.post("/platform/licenses/renew", payload);
  },

  verifyLicenseKey(license_key: string) {
    return http.post("/platform/licenses/verify", { license_key });
  },

  // ── P1：财务确认收款 / 运维实例清单 ──
  financeConfirmTicket(ticket_id: string, remarks?: string) {
    return http.post(`/platform/tickets/${ticket_id}/finance-confirm`, { remarks });
  },

  listInstances() {
    return http.get("/platform/instances");
  },

  // ── B2：邮件设置（仅 super_admin）──
  getMailSettings() {
    return http.get("/platform/settings/mail");
  },

  saveMailSettings(payload: {
    smtp_host: string;
    smtp_port: number;
    smtp_user: string;
    password: string;
    from_address: string;
  }) {
    return http.put("/platform/settings/mail", payload);
  },

  testMail(payload: {
    to: string;
    smtp_host?: string;
    smtp_port?: number;
    smtp_user?: string;
    password?: string;
    from_address?: string;
  }) {
    return http.post("/platform/settings/mail/test", payload);
  },
};
