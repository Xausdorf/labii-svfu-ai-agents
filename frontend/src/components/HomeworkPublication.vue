<script setup>
import { dialogBackdrop } from "../dialog-backdrop.js";
import { computed, onMounted, ref } from "vue";
import { dueLabel } from "../homework.js";
import AssistantReply from "./AssistantReply.vue";
import Icon from "./Icon.vue";
import "./homework.css";

const props = defineProps({
  preview: { type: Object, required: true },
  call: { type: Function, required: true },
  cancelLabel: { type: String, default: "Вернуться к редактированию" },
});
const emit = defineEmits(["cancelled", "published"]);
const dialog = ref(null);
const shown = ref(props.preview);
const assignment = computed(() => shown.value.assignment);
const announcement = computed(() => assignment.value.kind === "announcement");
const pending = ref("");
const error = ref("");
const stale = ref(false);
const cancelFailed = ref(false);

onMounted(() => dialog.value.showModal());

function reference() {
  const { assignment: { id, version }, token } = shown.value;
  return { id, version, token };
}

async function cancelPreview() {
  if (pending.value) return;
  pending.value = "cancel";
  try {
    const { assignment } = await props.call("cancel", reference());
    dialog.value.close();
    emit(assignment.publicationId ? "published" : "cancelled", assignment);
  } catch (problem) {
    if (problem.code === "homework_unavailable") {
      dialog.value.close();
      emit("cancelled");
    } else {
      cancelFailed.value = true;
      error.value = "Не удалось подтвердить отмену. Повторите попытку.";
    }
  } finally {
    pending.value = "";
  }
}

async function refresh() {
  if (pending.value) return;
  pending.value = "refresh";
  error.value = "";
  try {
    const { assignment } = await props.call("detail", { id: shown.value.assignment.id });
    const next = await props.call("preview", { id: assignment.id, version: assignment.version });
    if (next.token) {
      shown.value = next;
      stale.value = false;
    } else {
      dialog.value.close();
      emit("published", next.assignment);
    }
  } catch (problem) {
    error.value = problem.message;
  } finally {
    pending.value = "";
  }
}

async function publish() {
  if (pending.value || stale.value || cancelFailed.value) return;
  const fields = reference();
  pending.value = "publish";
  error.value = "";
  try {
    let result;
    try {
      result = await props.call("confirm", fields);
    } catch (problem) {
      if (problem.status && problem.status < 500) throw problem;
      error.value = "Проверяем статус публикации…";
      result = await props.call("detail", { id: fields.id }).catch(() => null);
      if (!result?.assignment?.publicationId || result.assignment.version !== fields.version) {
        error.value = "Статус пока не подтверждён. Повторите подтверждение.";
        return;
      }
    }
    dialog.value.close();
    emit("published", result.assignment);
  } catch (problem) {
    error.value = problem.message;
    stale.value = ["homework_stale", "homework_conflict"].includes(problem.code);
  } finally {
    pending.value = "";
  }
}
</script>

<template>
  <dialog ref="dialog" class="hw-dialog" aria-labelledby="hw-preview" v-on="dialogBackdrop" @cancel.prevent="cancelPreview">
    <div class="hw-dialog-head">
      <div><p class="hw-muted">Предпросмотр публикации · Версия {{ assignment.version }}</p><h2 id="hw-preview">{{ assignment.title }}</h2></div>
      <button type="button" class="hw-button hw-icon-button" aria-label="Закрыть предпросмотр" :disabled="Boolean(pending)" @click="cancelPreview"><Icon name="close" /></button>
    </div>
    <dl class="hw-details hw-preview-meta">
      <div><dt>Курс</dt><dd>{{ assignment.course }}</dd></div>
      <div><dt>Группа</dt><dd>{{ assignment.group }}</dd></div>
      <div v-if="announcement"><dt>Дата или срок</dt><dd>{{ assignment.announcementDate || "Не указаны" }}</dd></div>
      <div v-else><dt>Срок сдачи</dt><dd>{{ dueLabel(assignment.dueAt) }} по Якутску</dd></div>
    </dl>
    <section>
      <h3>{{ announcement ? "Текст объявления" : "Условие" }}</h3>
      <p v-if="announcement" class="hw-read-text">{{ assignment.body }}</p>
      <AssistantReply v-else :text="assignment.body" :first-heading-level="4" />
    </section>
    <section v-if="!announcement"><h3>Формат сдачи</h3><p>{{ assignment.format }}</p></section>
    <section v-if="!announcement"><h3>Критерии</h3><dl class="hw-rubric-read">
      <div v-for="(item, index) in assignment.criteria" :key="index"><dt>{{ item.title }}</dt><dd>{{ item.max }} б.</dd></div>
    </dl></section>
    <p v-if="error" class="hw-error" role="status">{{ error }}</p>
    <footer class="hw-actions">
      <button type="button" class="hw-button" :disabled="Boolean(pending)" autofocus @click="cancelPreview">{{ cancelLabel }}</button>
      <button v-if="stale" type="button" class="hw-button hw-primary" :disabled="Boolean(pending) || cancelFailed" @click="refresh">Открыть актуальную версию</button>
      <button v-else type="button" class="hw-button hw-primary" :disabled="Boolean(pending) || cancelFailed" @click="publish">
        {{ pending === "publish" ? "Публикуем…" : "Опубликовать для " + assignment.group }}
      </button>
    </footer>
  </dialog>
</template>
