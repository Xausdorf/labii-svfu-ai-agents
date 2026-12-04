<script setup>
import { nextTick, ref, watch } from "vue";

const props = defineProps({
  profile: { type: Object, required: true }, action: { type: Function, required: true },
  chatBusy: Boolean,
  registrationOpen: Boolean,
  supportEmail: { type: String, default: "" },
});
defineEmits(["back"]);
const form = ref("login");
const name = ref("");
const login = ref("");
const loginInput = ref(null);
const password = ref("");
const error = ref("");
const status = ref("");
const submitting = ref(false);

watch(() => props.profile, profile => {
  name.value = profile.guest ? "" : profile.displayName;
  login.value = "";
  password.value = "";
  error.value = "";
  status.value = "";
  form.value = "login";
}, { immediate: true });

function chooseForm(next) {
  if (form.value === next) return;
  form.value = next;
  password.value = "";
  error.value = "";
  status.value = "";
}

watch(() => props.registrationOpen, open => {
  if (!open && form.value === "register") {
    form.value = "login";
    password.value = "";
    nextTick(() => loginInput.value?.focus());
  }
});

async function submit(command) {
  if (submitting.value || props.chatBusy) return;
  submitting.value = true;
  error.value = "";
  status.value = "";
  const body = {};
  if (command === "profile" || command === "register") body.displayName = name.value.trim();
  if (command === "login" || command === "register") Object.assign(body, { login: login.value.trim(), password: password.value });
  try {
    await props.action(command, body);
    password.value = "";
    status.value = { profile: "Имя сохранено.", register: "Аккаунт создан.", login: "Вы вошли в аккаунт.", logout: "Вы вышли из аккаунта." }[command];
  } catch (cause) {
    error.value = cause.message;
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <section class="account-view" aria-labelledby="account-heading">
    <div class="account-column">
      <button type="button" class="back-link" @click="$emit('back')">
        <svg viewBox="0 0 24 24" class="icon" aria-hidden="true"><path d="m10 5-7 7 7 7m-7-7h17" /></svg>
        К чату
      </button>
      <div class="account-content glass-surface">
        <h1 id="account-heading" tabindex="-1">Личный кабинет</h1>
        <template v-if="profile.guest">
          <p class="account-description">{{ form === 'login' ? 'Для демодоступа введите логин и пароль жюри.' : 'При регистрации текущая история перейдёт в ваш аккаунт.' }}</p>
          <div v-if="registrationOpen" class="account-tabs" role="group" aria-label="Действие с аккаунтом">
            <button type="button" :aria-pressed="form === 'login'" :disabled="submitting" @click="chooseForm('login')">Вход</button>
            <button type="button" :aria-pressed="form === 'register'" :disabled="submitting" @click="chooseForm('register')">Регистрация</button>
          </div>
          <form :key="form" :aria-busy="submitting" @submit.prevent="submit(form)">
            <label v-if="form === 'register'">Имя
              <input v-model="name" autocomplete="name" maxlength="80" required />
            </label>
            <label>Логин
              <input ref="loginInput" v-model="login" autocomplete="username" autocapitalize="none" spellcheck="false" maxlength="48"
                :minlength="form === 'register' ? 3 : 1" :aria-describedby="form === 'register' ? 'login-hint' : undefined" required />
            </label>
            <p v-if="form === 'register'" id="login-hint" class="field-hint">От 3 до 48 символов. Подойдут буквы, цифры, точка, дефис и подчёркивание.</p>
            <label>Пароль
              <input v-model="password" type="password" :autocomplete="form === 'register' ? 'new-password' : 'current-password'"
                :minlength="form === 'register' ? 8 : 1" maxlength="128" :aria-describedby="form === 'register' ? 'password-hint' : undefined" required />
            </label>
            <p v-if="form === 'register'" id="password-hint" class="field-hint">Минимум 8 символов.</p>
            <button class="account-primary" :disabled="chatBusy || submitting" type="submit">
              {{ form === "register" ? (submitting ? "Создаём аккаунт…" : "Создать аккаунт") : (submitting ? "Входим…" : "Войти") }}
            </button>
          </form>
          <details v-if="form === 'login'" class="recovery-help">
            <summary>Забыли пароль?</summary>
            <p>Сообщите администратору сервиса свой логин в личном сообщении. После подтверждения, что аккаунт ваш, администратор поможет сменить пароль.</p>
            <a v-if="supportEmail" :href="'mailto:' + supportEmail">{{ supportEmail }}</a>
          </details>
        </template>
        <template v-else>
          <p class="account-description">Вы вошли как <strong>{{ profile.login }}</strong>.</p>
          <form :aria-busy="submitting" @submit.prevent="submit('profile')">
            <label>Имя в кабинете<input v-model="name" autocomplete="name" maxlength="80" required /></label>
            <div class="account-actions">
              <button type="submit" class="account-primary" :disabled="chatBusy || submitting || !name.trim() || name.trim() === profile.displayName">Сохранить</button>
              <button type="button" class="account-secondary" :disabled="chatBusy || submitting" @click="submit('logout')">Выйти</button>
            </div>
          </form>
        </template>
        <p v-if="chatBusy" class="field-hint" role="status">Дождитесь ответа ассистента, чтобы изменить аккаунт.</p>
        <p v-if="error" class="form-error" role="alert">{{ error }}</p>
        <p v-if="status" class="field-hint" role="status">{{ status }}</p>
      </div>
    </div>
  </section>
</template>

<style scoped>
.account-view { flex: 1; min-height: 0; overflow: auto; }
.account-column {
  width: min(30rem, calc(100% - 2 * var(--gutter)));
  margin: clamp(.5rem, 4vh, 2.5rem) auto max(2rem, env(safe-area-inset-bottom));
}
.account-content {
  padding: clamp(1.35rem, 3.8vw, 2.55rem);
  border-radius: var(--panel-radius);
}
.account-content h1 {
  margin: 0 0 .5rem;
  font-size: clamp(1.85rem, 4vw, 2.35rem);
  line-height: 1.15;
  letter-spacing: -.035em;
  font-weight: 570;
}
.account-description { margin: 0 0 1.45rem; color: var(--secondary); line-height: 1.5; }
.account-description strong { color: var(--ink); font-weight: 600; overflow-wrap: anywhere; }
.account-column button { min-height: 2.75rem; font: inherit; line-height: 1.3; }
.back-link, .account-secondary {
  display: inline-flex; align-items: center; gap: .45rem;
  border: 0; border-radius: var(--control-radius); background: transparent; color: var(--secondary);
}
.back-link { margin-bottom: .375rem; padding: .4rem .45rem; }
.back-link .icon { width: 1.05rem; height: 1.05rem; }
.back-link:hover, .account-secondary:hover:enabled { color: var(--ink); background: var(--control-hover); }

.account-tabs {
  display: flex; flex-wrap: wrap; gap: .1875rem;
  margin-bottom: 1.25rem; padding: .1875rem;
  border: 1px solid var(--control-border); border-radius: 2rem;
  background: var(--control-surface);
}
.account-tabs button {
  flex: 1 1 auto; padding: .45rem .45rem; white-space: nowrap;
  background: transparent; border: 1px solid transparent; border-radius: 2rem; color: var(--secondary);
}
.account-tabs [aria-pressed="false"]:hover:enabled { background: var(--control-hover); color: var(--ink); }
.account-tabs button:disabled { cursor: progress; }
.account-tabs [aria-pressed="true"] {
  color: var(--accent); font-weight: 600; background: var(--surface); border-color: var(--control-border);
  box-shadow: var(--control-light);
}

form { display: grid; gap: 1.15rem; }
label { display: grid; gap: .375rem; color: var(--ink); font-size: .94rem; font-weight: 520; }
input {
  width: 100%; min-width: 0; min-height: 2.95rem; padding: .55rem .8rem;
  border: 1px solid var(--control-border); border-radius: var(--control-radius);
  background: var(--control-surface); color: var(--ink); caret-color: var(--accent); box-shadow: var(--control-light);
  font: inherit; font-size: 1rem; font-weight: 400;
}
input:focus-visible { border-color: var(--focus); }
.field-hint, .form-error { margin-top: .9rem; color: var(--secondary); line-height: 1.45; overflow-wrap: anywhere; }
form .field-hint { margin: -.75rem 0 0; font-size: .9375rem; }
.recovery-help { margin-top: .65rem; }
.recovery-help summary, .recovery-help a { color: var(--accent); text-underline-offset: .16em; }
.recovery-help summary { padding-block: .6rem; cursor: pointer; }
.recovery-help p { margin: 0 0 .5rem; color: var(--secondary); line-height: 1.5; }
.recovery-help a { overflow-wrap: anywhere; }
.form-error { color: var(--error); }
.account-actions { display: flex; align-items: center; justify-content: space-between; gap: .75rem; flex-wrap: wrap; }
.account-actions, form > .account-primary { margin-top: .3rem; }
.account-primary {
  padding: .6rem 1.25rem; border: 1px solid transparent; border-radius: 2rem;
  background: var(--primary-fill); color: var(--on-accent); box-shadow: var(--primary-shadow);
}
.account-content .account-primary { font-weight: 600; }
.account-primary:hover:enabled, .account-primary:active:enabled { background: var(--button-hover); }
.account-primary:disabled { background: var(--disabled-fill); color: var(--disabled-ink); box-shadow: none; cursor: default; }
.account-secondary { padding: .45rem 1.05rem; color: var(--accent); border: 1px solid var(--control-border); border-radius: 2rem;
  background: var(--control-surface); box-shadow: var(--control-light); }
.account-secondary:disabled { color: var(--disabled-ink); cursor: default; }
form[aria-busy="true"] .account-primary { cursor: progress; }
@media (max-height: 33rem) {
  .account-column { margin-top: 0; }
}
@media (forced-colors: active) {
  .account-primary { border-color: ButtonText; }
  .account-primary:disabled { border-color: GrayText; }
  .account-tabs [aria-pressed="true"] { border-color: Highlight; text-decoration: underline; }
}
</style>
