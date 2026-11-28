<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
        <button
          v-if="meta.key === 'manifest'"
          class="btn"
          data-testid="open-issue-board"
          type="button"
          @click="openIssueBoard"
        >
          核对签发原件
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <section v-if="meta.key === 'manifest' && board" class="issue-board" data-testid="issue-board">
      <header class="issue-head">
        <strong>签发号 {{ board.签发号 }} · 航次 {{ board.航次编号 }} · 靠港 {{ board.靠港编号 }}</strong>
        <span class="issue-total">原件 {{ board.件数合计 }} 件（与签发时一致）</span>
      </header>
      <p class="issue-message" data-testid="issue-message">{{ board.message }}</p>
      <table class="data-table">
        <thead>
          <tr><th>货票</th><th>货物品名</th><th>件数</th><th>卸货港</th><th>补卸凭据</th><th>交接结论</th></tr>
        </thead>
        <tbody>
          <tr v-for="ticket in board.货票" :key="ticket.货票号" :data-testid="`issue-ticket-${ticket.货票号}`">
            <td>{{ ticket.货票号 }}</td>
            <td>{{ ticket.货物品名 }}</td>
            <td>{{ ticket.件数 }}</td>
            <td>{{ ticket.卸货港 }}</td>
            <td>{{ ticket.补卸凭据号 || '—' }}</td>
            <td>{{ ticket.交接结论 }}</td>
          </tr>
        </tbody>
      </table>
      <p class="issue-next" data-testid="issue-next">{{ board.next_step }}</p>
      <p class="issue-guard">{{ board.same_port_call_guard }}</p>
      <div class="page-actions">
        <button class="btn" data-testid="download-original" type="button" @click="downloadOriginalFile">
          下载 {{ board.签发号 }} 原件
        </button>
        <button class="btn ghost" type="button" @click="board = null">收起</button>
      </div>
    </section>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-if="meta.key === 'manifest' && row.签发号"
              class="link"
              type="button"
              :data-testid="`issue-${row.id}`"
              @click="showIssue(String(row.签发号))"
            >
              核对原件
            </button>
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="handoverRow" class="modal-backdrop" data-testid="handover-modal">
      <form class="modal" @submit.prevent="submitHandover">
        <h3>交接核销</h3>
        <p class="page-desc">
          把补卸凭据核销到具体的已签发舱单；只接受同一签发号、同一航次、同一靠港的凭据。
        </p>
        <label class="create-field">
          <span>签发号</span>
          <input v-model="handoverValues.issueNo" data-testid="handover-issue" required />
        </label>
        <label class="create-field">
          <span>补卸凭据号</span>
          <input v-model="handoverValues.voucherNo" data-testid="handover-voucher" required />
        </label>
        <label class="create-field">
          <span>核销人员</span>
          <input v-model="handoverValues.operator" data-testid="handover-operator" />
        </label>
        <p class="page-desc">货票 {{ handoverRow.货票号 || '—' }} · {{ handoverRow.件数 }} 件</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="handoverRow = null">取消</button>
          <button class="btn primary" data-testid="submit-handover" type="submit" :disabled="handingOver">
            {{ handingOver ? '核销中…' : '确认核销' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input
            v-model="createValues[field]"
            :data-testid="`create-${field}`"
            :required="!(meta.optionalFields ?? []).includes(field)"
          />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  downloadOriginal,
  loadIssueBoard,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { IssueBoard } from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const board = ref<IssueBoard | null>(null)
const lastIssueNo = ref('')
const handoverRow = ref<EntryRow | null>(null)
const handoverValues = ref({ issueNo: '', voucherNo: '', operator: '' })
const handingOver = ref(false)
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === meta.statuses[meta.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

function openIssueBoard() {
  errorMessage.value = ''
  const issueNo = window.prompt('输入要核对的签发号（例如 M7）', lastIssueNo.value || 'M7')
  if (!issueNo) return
  void showIssue(issueNo)
}

async function showIssue(issueNo: string) {
  lastIssueNo.value = issueNo.trim()
  await refreshBoard(lastIssueNo.value)
}

async function refreshBoard(issueNo: string) {
  try {
    board.value = await loadIssueBoard(issueNo)
  } catch (error) {
    board.value = null
    errorMessage.value = error instanceof Error ? error.message : '签发原件读取失败'
  }
}

async function downloadOriginalFile() {
  if (!board.value) return
  errorMessage.value = ''
  try {
    await downloadOriginal(board.value.签发号)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '原件下载失败'
  }
}

function openHandover(row: EntryRow) {
  handoverRow.value = row
  handoverValues.value = {
    issueNo: String(row.关联签发号 || ''),
    voucherNo: String(row.补卸凭据号 || ''),
    operator: '',
  }
  errorMessage.value = ''
}

async function submitHandover() {
  if (!handoverRow.value) return
  handingOver.value = true
  errorMessage.value = ''
  try {
    const remark = `签发号=${handoverValues.value.issueNo} 凭据号=${handoverValues.value.voucherNo} 核销人员=${handoverValues.value.operator}`
    const result = await applyAction(meta.key, Number(handoverRow.value.id), '交接核销', remark)
    if (!result.ok) throw new Error(result.message)
    handoverRow.value = null
    await reload()
    if (lastIssueNo.value) await refreshBoard(lastIssueNo.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '交接核销失败'
  } finally {
    handingOver.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  if (action === '交接核销') {
    openHandover(row)
    return
  }
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
    if (meta.key === 'cargo' && lastIssueNo.value) {
      await refreshBoard(lastIssueNo.value)
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(async () => {
  await reload()
  if (meta.key === 'manifest' && !lastIssueNo.value) {
    const signed = rows.value.find((row) => row.签发号)
    if (signed) await showIssue(String(signed.签发号))
  }
})
</script>
