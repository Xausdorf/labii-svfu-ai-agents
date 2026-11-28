<script setup>
import { ref, watch } from "vue";

const props = defineProps({
  profile: { type: Object, required: true }, action: { type: Function, required: true },
  chatBusy: Boolean,
});
defineEmits(["back"]);
const form = ref("login");
const name = ref("");
const login = ref("");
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
  form.value = next;
  password.value = "";
  error.value = "";
  status.value = "";
}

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
    <div class="account-content">
      <button type="button" class="back-link" @click="$emit('back')">
        <svg viewBox="0 0 24 24" class="icon" aria-hidden="true"><path d="m10 5-7 7 7 7m-7-7h17" /></svg>
        К чату
      </button>
      <h1 id="account-heading" tabindex="-1">Личный кабинет</h1>
      <template v-if="profile.guest">
        <p class="account-description">Сейчас вы в гостевом режиме. При регистрации текущая история перейдёт в ваш аккаунт.</p>
        <div class="account-tabs" role="group" aria-label="Действие с аккаунтом">
          <button type="button" :aria-pressed="form === 'login'" :disabled="submitting" @click="chooseForm('login')">Вход</button>
          <button type="button" :aria-pressed="form === 'register'" :disabled="submitting" @click="chooseForm('register')">Регистрация</button>
        </div>
        <form :key="form" :aria-busy="submitting" @submit.prevent="submit(form)">
          <label v-if="form === 'register'">Имя
            <input v-model="name" autocomplete="name" maxlength="80" required />
          </label>
          <label>Логин
            <input v-model="login" autocomplete="username" autocapitalize="none" spellcheck="false" maxlength="48"
              :minlength="form === 'register' ? 3 : 1" required />
          </label>
          <label>Пароль
            <input v-model="password" type="password" :autocomplete="form === 'register' ? 'new-password' : 'current-password'"
              :minlength="form === 'register' ? 8 : 1" maxlength="128" :aria-describedby="form === 'register' ? 'password-hint' : undefined" required />
          </label>
          <p v-if="form === 'register'" id="password-hint" class="field-hint">Минимум 8 символов.</p>
          <button class="account-primary" :disabled="chatBusy || submitting" type="submit">
            {{ form === "register" ? (submitting ? "Создаём аккаунт…" : "Создать аккаунт") : (submitting ? "Входим…" : "Войти") }}
          </button>
        </form>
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
  </section>
</template>

<style scoped>
.account-view { flex: 1; min-height: 0; overflow: auto; }
.account-content {
  width: min(27rem, calc(100% - 2 * var(--gutter)));
  margin: clamp(.75rem, 6vh, 3.5rem) auto max(2.5rem, env(safe-area-inset-bottom));
}
.account-content h1 {
  margin: 1.1rem 0 .5rem;
  font-size: 2rem;
  line-height: 1.15;
  letter-spacing: -.025em;
  font-weight: 620;
}
.account-description { margin-bottom: 1.65rem; color: var(--secondary); line-height: 1.5; }
.account-description strong { color: var(--ink); font-weight: 600; overflow-wrap: anywhere; }
.account-content button { min-height: 2.75rem; font: inherit; line-height: 1.3; }
.back-link, .account-secondary {
  display: inline-flex; align-items: center; gap: .45rem;
  border: 0; border-radius: .45rem; background: transparent; color: var(--secondary);
}
.back-link { padding: .4rem .35rem .4rem 0; }
.back-link .icon { width: 1.05rem; height: 1.05rem; }
.back-link:hover, .account-secondary:hover:enabled { color: var(--ink); text-decoration: underline; text-underline-offset: .18em; }

.account-tabs {
  position: relative; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
  margin-bottom: 1.5rem; border-bottom: 1px solid var(--disabled-fill);
}
.account-tabs button {
  min-width: 0; padding: .45rem .35rem;
  background: transparent; border: 0; border-radius: .4rem .4rem 0 0; color: var(--secondary);
}
.account-tabs button:hover:enabled { background: var(--user-fill); color: var(--ink); }
.account-tabs button:disabled { cursor: progress; }
.account-tabs [aria-pressed="true"] { color: var(--ink); font-weight: 650; }
.account-tabs::after {
  content: ""; position: absolute; inset-inline-start: 0; inset-block-end: -1px; width: 50%;
  border-bottom: 2px solid var(--ink); pointer-events: none;
}
.account-tabs:has(:last-child[aria-pressed="true"])::after { transform: translateX(100%); }
@media (prefers-reduced-motion: no-preference) {
  .account-tabs::after { transition: transform 160ms cubic-bezier(.16, 1, .3, 1); }
}

form { display: grid; gap: 1.05rem; }
label { display: grid; gap: .35rem; font-weight: 600; }
input {
  width: 100%; min-width: 0; min-height: 2.85rem; padding: .55rem .75rem;
  border: 1px solid var(--stroke); border-radius: .6rem;
  background: var(--surface); color: var(--ink); caret-color: var(--ink);
  font: inherit; font-weight: 400;
}
input:focus-visible { border-color: var(--focus); }
.field-hint, .form-error { margin-top: .9rem; color: var(--secondary); line-height: 1.45; overflow-wrap: anywhere; }
form .field-hint { margin: -.75rem 0 0; font-size: .9375rem; }
.form-error { color: var(--error); }
.account-actions { display: flex; align-items: center; justify-content: space-between; gap: .75rem; flex-wrap: wrap; }
.account-actions, form > .account-primary { margin-top: .3rem; }
.account-primary {
  padding: .55rem 1.25rem; border: 1px solid transparent; border-radius: .6rem;
  background: var(--accent); color: var(--on-accent);
}
.account-content .account-primary { font-weight: 600; }
.account-primary:hover:enabled, .account-primary:active:enabled { background: var(--button-hover); }
.account-primary:disabled { background: var(--disabled-fill); color: var(--disabled-ink); cursor: default; }
.account-secondary { padding: .4rem .6rem; }
.account-secondary:disabled { color: var(--disabled-ink); cursor: default; }
form[aria-busy="true"] .account-primary { cursor: progress; }
@media (max-height: 33rem) {
  .account-content { margin-top: .5rem; }
  .account-content h1 { margin-top: .6rem; }
}
@media (forced-colors: active) {
  .account-primary { border-color: ButtonText; }
  .account-primary:disabled { border-color: GrayText; }
}
</style>
