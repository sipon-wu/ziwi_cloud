<template>
  <div class="max-w-md mx-auto bg-white rounded-xl border border-gray-200 p-6">
    <h2 class="text-base font-semibold text-gray-800 mb-4">修改密码</h2>

    <div v-if="msg" class="bg-green-50 text-green-700 text-sm px-4 py-2 rounded-lg mb-3">{{ msg }}</div>
    <div v-if="err" class="bg-red-50 text-red-600 text-sm px-4 py-2 rounded-lg mb-3">{{ err }}</div>

    <form @submit.prevent="submit" class="space-y-4">
      <div>
        <label class="block text-sm font-medium text-gray-700 mb-1">原密码</label>
        <input
          v-model="form.old_password"
          type="password"
          required
          autocomplete="current-password"
          class="w-full px-3 py-2.5 border border-gray-300 rounded-lg outline-none focus:ring-2 focus:ring-blue-500"
        />
      </div>
      <div>
        <label class="block text-sm font-medium text-gray-700 mb-1">新密码</label>
        <input
          v-model="form.new_password"
          type="password"
          required
          minlength="6"
          autocomplete="new-password"
          class="w-full px-3 py-2.5 border border-gray-300 rounded-lg outline-none focus:ring-2 focus:ring-blue-500"
        />
      </div>
      <div>
        <label class="block text-sm font-medium text-gray-700 mb-1">确认新密码</label>
        <input
          v-model="form.confirm"
          type="password"
          required
          minlength="6"
          autocomplete="new-password"
          class="w-full px-3 py-2.5 border border-gray-300 rounded-lg outline-none focus:ring-2 focus:ring-blue-500"
        />
      </div>
      <button
        type="submit"
        :disabled="saving"
        class="w-full bg-blue-600 hover:bg-blue-700 text-white font-medium py-2.5 rounded-lg disabled:opacity-50"
      >
        {{ saving ? '提交中…' : '确认修改' }}
      </button>
    </form>
    <p class="text-xs text-gray-400 mt-3">修改成功后，当前账号在所有设备的登录状态将失效，需重新登录。</p>
  </div>

  <!-- 邮件设置（B2，仅超管） -->
  <div v-if="auth.isSuperAdmin()" class="max-w-md mx-auto bg-white rounded-xl border border-gray-200 p-6 mt-6">
    <h2 class="text-base font-semibold text-gray-800 mb-1">邮件设置（SMTP）</h2>
    <p class="text-xs text-gray-500 mb-4">
      授权码由主理人在此填写，保存后加密落库、页面只显示 ••••••••，永不回明文。
      腾讯企业邮：smtp.exmail.qq.com / 465 / xw@ziwi.cn / 客户端专用密码；QQ 域名邮箱：smtp.qq.com / 465 / QQ 号 / 16 位授权码。发件人不匹配会被 550 拒绝。
    </p>
    <div v-if="mailMsg" class="bg-green-50 text-green-700 text-sm px-4 py-2 rounded-lg mb-3">{{ mailMsg }}</div>
    <div v-if="mailErr" class="bg-red-50 text-red-600 text-sm px-4 py-2 rounded-lg mb-3">{{ mailErr }}</div>
    <form @submit.prevent="saveMail" class="space-y-3">
      <div>
        <label class="block text-sm font-medium text-gray-700 mb-1">SMTP 服务器</label>
        <input v-model="mail.smtp_host" type="text" required class="w-full px-3 py-2 border border-gray-300 rounded-lg outline-none focus:ring-2 focus:ring-blue-500" />
      </div>
      <div class="grid grid-cols-2 gap-3">
        <div>
          <label class="block text-sm font-medium text-gray-700 mb-1">端口</label>
          <input v-model.number="mail.smtp_port" type="number" required class="w-full px-3 py-2 border border-gray-300 rounded-lg outline-none focus:ring-2 focus:ring-blue-500" />
        </div>
        <div>
          <label class="block text-sm font-medium text-gray-700 mb-1">登录账号</label>
          <input v-model="mail.smtp_user" type="text" required class="w-full px-3 py-2 border border-gray-300 rounded-lg outline-none focus:ring-2 focus:ring-blue-500" />
        </div>
      </div>
      <div>
        <label class="block text-sm font-medium text-gray-700 mb-1">
          授权码 / 客户端专用密码（{{ mail.configured ? '已配置，留空表示保留' : '必填' }}）
        </label>
        <input v-model="mail.password" type="password" autocomplete="new-password" class="w-full px-3 py-2 border border-gray-300 rounded-lg outline-none focus:ring-2 focus:ring-blue-500" />
        <p class="text-xs text-gray-400 mt-1">腾讯企业邮：smtp.exmail.qq.com / 465 / xw@ziwi.cn / 客户端专用密码；QQ 域名邮箱：smtp.qq.com / 465 / QQ 号 / 16 位授权码。发件人不匹配会被 550 拒绝。</p>
      </div>
      <div>
        <label class="block text-sm font-medium text-gray-700 mb-1">发件人地址</label>
        <input v-model="mail.from_address" type="text" required class="w-full px-3 py-2 border border-gray-300 rounded-lg outline-none focus:ring-2 focus:ring-blue-500" />
      </div>
      <div>
        <label class="block text-sm font-medium text-gray-700 mb-1">测试收件地址</label>
        <input v-model="mail.test_to" type="email" class="w-full px-3 py-2 border border-gray-300 rounded-lg outline-none focus:ring-2 focus:ring-blue-500" />
      </div>
      <div class="flex gap-3">
        <button type="submit" :disabled="mailSaving" class="bg-blue-600 hover:bg-blue-700 text-white font-medium px-4 py-2 rounded-lg disabled:opacity-50">
          {{ mailSaving ? '保存中…' : '保存配置' }}
        </button>
        <button type="button" :disabled="mailSaving || !mail.test_to" @click="testMail" class="bg-gray-100 hover:bg-gray-200 text-gray-700 font-medium px-4 py-2 rounded-lg disabled:opacity-50">
          测试发信
        </button>
      </div>
    </form>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from "vue";
import { useRouter } from "vue-router";
import { useAuthStore } from "../stores/auth";
import { cloudApi, extractError } from "../api/cloud-auth";

const router = useRouter();
const auth = useAuthStore();

const form = ref({ old_password: "", new_password: "", confirm: "" });
const saving = ref(false);
const msg = ref("");
const err = ref("");

async function submit() {
  saving.value = true;
  msg.value = "";
  err.value = "";
  if (form.value.new_password !== form.value.confirm) {
    err.value = "两次输入的新密码不一致";
    saving.value = false;
    return;
  }
  try {
    await cloudApi.changePassword(form.value.old_password, form.value.new_password);
    msg.value = "密码已修改，正在退出登录…";
    setTimeout(() => {
      auth.logout();
      router.push("/login");
    }, 1200);
  } catch (e: any) {
    err.value = extractError(e);
  } finally {
    saving.value = false;
  }
}

// ── B2 邮件设置 ──
const mail = ref({
  smtp_host: "smtp.exmail.qq.com",
  smtp_port: 465,
  smtp_user: "",
  password: "",
  from_address: "xw@ziwi.cn",
  test_to: "",
  configured: false,
});
const mailSaving = ref(false);
const mailMsg = ref("");
const mailErr = ref("");

async function loadMail() {
  if (!auth.isSuperAdmin()) return;
  try {
    const res = await cloudApi.getMailSettings();
    const d = res.data?.data ?? res.data;
    if (d && d.smtp_host) {
      mail.value.smtp_host = d.smtp_host;
      mail.value.smtp_port = d.smtp_port;
      mail.value.smtp_user = d.smtp_user;
      mail.value.from_address = d.from_address;
      mail.value.configured = !!d.configured;
    }
  } catch (e: any) {
    mailErr.value = extractError(e);
  }
}

async function saveMail() {
  mailSaving.value = true;
  mailMsg.value = "";
  mailErr.value = "";
  try {
    await cloudApi.saveMailSettings({
      smtp_host: mail.value.smtp_host,
      smtp_port: mail.value.smtp_port,
      smtp_user: mail.value.smtp_user,
      password: mail.value.password,
      from_address: mail.value.from_address,
    });
    mail.value.password = "";
    mailMsg.value = "邮件设置已保存（授权码已加密）";
    await loadMail();
  } catch (e: any) {
    mailErr.value = extractError(e);
  } finally {
    mailSaving.value = false;
  }
}

async function testMail() {
  mailSaving.value = true;
  mailMsg.value = "";
  mailErr.value = "";
  try {
    await cloudApi.testMail({
      to: mail.value.test_to,
      smtp_host: mail.value.smtp_host,
      smtp_port: mail.value.smtp_port,
      smtp_user: mail.value.smtp_user,
      password: mail.value.password || undefined,
      from_address: mail.value.from_address,
    });
    mailMsg.value = "测试邮件已发送，请查收";
  } catch (e: any) {
    mailErr.value = extractError(e);
  } finally {
    mailSaving.value = false;
  }
}

onMounted(loadMail);
</script>
