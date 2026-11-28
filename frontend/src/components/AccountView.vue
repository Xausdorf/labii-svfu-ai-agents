<script setup>
import { ref, watch } from "vue";
import TeacherMemory from "./TeacherMemory.vue";

const props = defineProps({
  profile: { type: Object, required: true }, action: { type: Function, required: true },
  subjects: { type: Array, required: true }, post: { type: Function, required: true },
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
    <div class="account-column">
      <button type="button" class="back-link" @click="$emit('back')">
        <svg viewBox="0 0 24 24" class="icon" aria-hidden="true"><path d="m10 5-7 7 7 7m-7-7h17" /></svg>
        К чату
      </button>
      <div class="account-content glass-surface">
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
        <TeacherMemory :key="profile.id" :owner="profile.id" :subjects="subjects" :post="post" />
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
  padding: clamp(1rem, 3vw, 2rem);
  border-radius: var(--panel-radius);
}
.account-content h1 {
  margin: 0 0 .5rem;
  font-size: clamp(1.7rem, 4vw, 2rem);
  line-height: 1.15;
  letter-spacing: -.025em;
  font-weight: 620;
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
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .1875rem;
  margin-bottom: 1.25rem; padding: .1875rem;
  border: 1px solid var(--control-border); border-radius: calc(var(--control-radius) + .1875rem);
  background: var(--control-surface);
}
.account-tabs button {
  min-width: 0; padding: .45rem .25rem; overflow-wrap: anywhere;
  background: transparent; border: 1px solid transparent; border-radius: var(--control-radius); color: var(--secondary);
}
.account-tabs [aria-pressed="false"]:hover:enabled { background: var(--control-hover); color: var(--ink); }
.account-tabs button:disabled { cursor: progress; }
.account-tabs [aria-pressed="true"] {
  color: var(--ink); font-weight: 650; background: var(--surface); border-color: var(--control-border);
}

form { display: grid; gap: 1.05rem; }
label { display: grid; gap: .35rem; color: var(--secondary); font-weight: 570; }
input {
  width: 100%; min-width: 0; min-height: 2.85rem; padding: .55rem .75rem;
  border: 1px solid var(--control-border); border-radius: var(--control-radius);
  background: var(--control-surface); color: var(--ink); caret-color: var(--ink);
  font: inherit; font-weight: 400;
}
input:focus-visible { border-color: var(--focus); }
.field-hint, .form-error { margin-top: .9rem; color: var(--secondary); line-height: 1.45; overflow-wrap: anywhere; }
form .field-hint { margin: -.75rem 0 0; font-size: .9375rem; }
.form-error { color: var(--error); }
.account-actions { display: flex; align-items: center; justify-content: space-between; gap: .75rem; flex-wrap: wrap; }
.account-actions, form > .account-primary { margin-top: .3rem; }
.account-primary {
  padding: .55rem 1.25rem; border: 1px solid transparent; border-radius: var(--control-radius);
  background: var(--accent); color: var(--on-accent);
}
.account-content .account-primary { font-weight: 600; }
.account-primary:hover:enabled, .account-primary:active:enabled { background: var(--button-hover); }
.account-primary:disabled { background: var(--disabled-fill); color: var(--disabled-ink); cursor: default; }
.account-secondary { padding: .4rem .6rem; }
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
