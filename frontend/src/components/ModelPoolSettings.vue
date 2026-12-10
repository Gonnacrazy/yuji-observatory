<script lang="ts">
export interface ModelProfile {
  id: string
  label: string
  base_url: string
  model: string
  api_key?: string
  has_key: boolean
  in_pool: boolean
}

export interface ModelPool {
  enabled: boolean
  default_id: string | null
  profiles: ModelProfile[]
}
</script>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { Plus, Trash2 } from 'lucide-vue-next'

const pool = defineModel<ModelPool>({ required: true })
const selectedId = ref<string | null>(null)
const labelInput = ref<HTMLInputElement | null>(null)
const profiles = computed(() => pool.value.profiles)
const selected = computed(() => profiles.value.find(p => p.id === selectedId.value))
const isReady = (p: ModelProfile) => Boolean(p.base_url.trim() && p.model.trim() && (p.api_key?.trim() || p.has_key))
const participants = computed(() => profiles.value.filter(p => p.in_pool))
const defaultProfile = computed(() => profiles.value.find(p => p.id === pool.value.default_id))
const poolProblem = computed(() => {
  if (!pool.value.enabled) return ''
  if (!participants.value.length) return '请至少选择一组配置加入轮询。'
  if (participants.value.some(p => !isReady(p))) return '请补齐参加轮询的配置。'
  return ''
})

watch(profiles, rows => {
  if (!rows.some(p => p.id === selectedId.value)) selectedId.value = pool.value.default_id
}, { immediate: true })

async function addProfile() {
  const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('')
  profiles.value.push({ id, label: '', base_url: '', model: '', has_key: false, in_pool: false })
  pool.value.default_id ??= id
  selectedId.value = id
  await nextTick()
  labelInput.value?.focus()
}

function removeProfile(profile: ModelProfile) {
  if (profile.has_key && !window.confirm(`移除「${profile.label}」？保存后，此组已存的 API Key 也会删除。`)) return
  const remaining = profiles.value.filter(p => p.id !== profile.id)
  if (pool.value.default_id === profile.id) pool.value.default_id = remaining[0]?.id ?? null
  pool.value.profiles = remaining
}
</script>

<template>
  <section class="model-settings" aria-labelledby="model-pool-heading">
    <div class="model-heading">
      <div>
        <h3 id="model-pool-heading">模型接口</h3>
        <p class="muted">使用兼容 Chat Completions 的服务。API Key 保存后只显示配置状态。</p>
      </div>
      <button type="button" class="button compact" :disabled="profiles.length >= 20" @click="addProfile">
        <Plus :size="15" />新增配置
      </button>
    </div>
    <div class="route-controls">
      <div class="route-toggle">
        <label class="checkbox-label"><input v-model="pool.enabled" type="checkbox" />启用模型轮询</label>
        <p class="muted">{{ pool.enabled ? `已选 ${participants.length} 组。按列表顺序为需调用模型的任务轮换。` : '关闭时，所有模型任务均使用默认组。' }}</p>
        <p v-if="poolProblem" class="route-error" role="status">{{ poolProblem }}</p>
        <p v-else-if="!pool.enabled && defaultProfile && !isReady(defaultProfile)" class="route-error">默认组尚未配齐，模型调用不可用。</p>
      </div>
      <label v-if="profiles.length">
        默认组
        <select v-model="pool.default_id">
          <option v-for="p in profiles" :key="p.id" :value="p.id">{{ p.label || '未命名配置' }}</option>
        </select>
      </label>
    </div>

    <div v-if="profiles.length" class="profile-workspace">
      <ul class="profile-list" aria-label="模型配置">
        <li v-for="p in profiles" :key="p.id">
          <button type="button" :aria-pressed="p.id === selectedId" @click="selectedId = p.id">
            <strong>{{ p.label || '未命名配置' }}</strong>
            <small v-if="p.model">{{ p.model }}</small>
            <span v-if="p.id === pool.default_id || p.in_pool">
              {{ [p.id === pool.default_id ? '默认' : '', p.in_pool ? '参与轮询' : ''].filter(Boolean).join(' · ') }}
            </span>
          </button>
        </li>
      </ul>
      <div v-if="selected" class="profile-editor" :key="selected.id">
        <label>配置名称<input ref="labelInput" v-model="selected.label" required maxlength="80" placeholder="例如 DeepSeek 主接口" /></label>
        <label>API Base URL<input v-model="selected.base_url" type="url" maxlength="500" placeholder="https://provider.example/v1" /></label>
        <div class="model-fields">
          <label>模型名称<input v-model="selected.model" maxlength="150" placeholder="填写服务商提供的模型 ID" /></label>
          <label>
            API Key
            <input v-model="selected.api_key" type="password" maxlength="1000" autocomplete="new-password"
                   :placeholder="selected.has_key ? '已保存，留空保留' : '填写本组 API Key'" />
          </label>
        </div>
        <div class="profile-actions">
          <label class="checkbox-label"><input v-model="selected.in_pool" type="checkbox" />加入轮询</label>
          <button type="button" class="icon-button profile-remove" title="移除配置" aria-label="移除配置" @click="removeProfile(selected)">
            <Trash2 :size="16" />
          </button>
        </div>
      </div>
    </div>
    <p v-else class="model-empty muted">新增一组配置后即可调用模型，现有采集和检索继续可用。</p>
  </section>
</template>

<style scoped>
.model-settings { display: grid; gap: 14px; }
.model-heading, .profile-actions { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.model-heading > .button { flex-shrink: 0; }
.model-settings .muted, .route-error { font-size: 12px; line-height: 1.6; }
.model-heading .muted, .route-toggle p { margin-top: 4px; }
.route-controls { display: grid; grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr); align-items: start; gap: 12px; padding: 12px 14px; background: var(--surface-alt, #edf1f7); border-radius: 8px; }
.route-toggle { min-width: 0; align-self: center; }
.route-error { color: #963d2f; }
.profile-workspace { display: grid; grid-template-columns: minmax(120px, 1fr) minmax(0, 2.9fr); gap: 16px; align-items: start; }
.profile-list { display: grid; gap: 4px; list-style: none; padding: 0; max-height: 310px; overflow: auto; }
.profile-list button { display: grid; gap: 3px; text-align: left; width: 100%; padding: 8px 10px; border: 1px solid transparent; border-radius: 7px; min-height: 42px; }
.profile-list button:hover { background: var(--surface-alt, #edf1f7); }
.profile-list button[aria-pressed="true"] { border-color: var(--border); background: var(--surface-alt, #edf1f7); }
.profile-list button strong, .profile-list button small { overflow-wrap: anywhere; }
.profile-list button small, .profile-list button span { font-size: 11px; color: var(--muted); }
.profile-editor { display: grid; gap: 10px; min-width: 0; }
.model-fields { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 10px; }
.profile-remove:hover { color: #963d2f; }
.model-empty { padding: 12px 0; }
@media (max-width: 580px) {
  .route-controls, .model-fields, .profile-workspace { grid-template-columns: minmax(0, 1fr); }
  .profile-list { max-height: 148px; }
}
</style>
