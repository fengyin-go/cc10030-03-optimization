import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  remark?: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, remark }),
  })
  return await response.json()
}

/**
 * 下载 CSV：中途断线时用 Range 从已收到的字节续传，
 * 最终拿到的字节和服务端一次给出的完整文件一致。
 */
async function downloadResumable(path: string, filename: string): Promise<void> {
  const chunks: Uint8Array[] = []
  let received = 0
  let etag = ''
  let total: number | null = null

  while (total === null || received < total) {
    const headers: Record<string, string> = {}
    if (received > 0) {
      headers.Range = `bytes=${received}-`
      if (etag) headers['If-Range'] = etag
    }
    const response = await request(path, { headers })
    if (!response.ok) throw new Error(`业务数据导出失败（HTTP ${response.status}）`)
    if (received > 0 && response.status === 200) {
      // 服务端内容已变化（ETag 不匹配时忽略 Range），旧片段不能续拼，从头重取
      chunks.length = 0
      received = 0
    }
    const responseEtag = response.headers.get('ETag') ?? ''
    if (!etag) etag = responseEtag
    const contentRange = response.headers.get('Content-Range')
    if (contentRange) {
      const match = /\/(\d+)$/.exec(contentRange)
      if (match) total = Number(match[1])
    } else {
      total = Number(response.headers.get('Content-Length') ?? 0) || 0
    }

    if (!response.body) {
      const buffer = new Uint8Array(await response.arrayBuffer())
      chunks.push(buffer)
      received += buffer.byteLength
      break
    }

    const reader = response.body.getReader()
    const attemptStart = received
    try {
      for (;;) {
        const { done, value } = await reader.read()
        if (done) break
        if (!value) continue
        chunks.push(value)
        received += value.byteLength
      }
    } catch (error) {
      // 网络中断：保留已收到的片段，下一轮用 Range 接着取；
      // 若这一轮完全没拿到新数据则不再空转，把错误交给页面。
      if (total !== null && received >= total) break
      if (received === attemptStart) throw error
    }
  }

  const blob = new Blob(chunks as BlobPart[], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  await downloadResumable(`/api/${key}/export?${query}`, `${key}.csv`)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

export type IssueBoardTicket = {
  货票号: string
  货物编号: number
  货物品名: string
  托运方: string
  件数: number
  卸货港: string
  补卸凭据号: string
  凭据状态: string
  卸货确认时间: string
  交接结论: string
  可交付: boolean
  已交接: boolean
}

export type IssueBoard = {
  签发号: string
  舱单编号: number
  航次编号: string
  靠港编号: string
  签发时间: string
  件数合计: number
  吨位合计: number
  货票: IssueBoardTicket[]
  可交付货票: IssueBoardTicket[]
  待理货货票: IssueBoardTicket[]
  已交接货票: IssueBoardTicket[]
  理货齐套: boolean
  可交付件数: number
  待理货件数: number
  message: string
  next_step: string
  same_port_call_guard: string
}

export async function loadIssueBoard(issueNo: string): Promise<IssueBoard> {
  const response = await request(`/api/manifest/issue/${encodeURIComponent(issueNo.trim())}`)
  if (!response.ok) throw new Error(`签发号 ${issueNo} 读取失败，请确认原件已签发`)
  return (await response.json()) as IssueBoard
}

export async function downloadOriginal(issueNo: string): Promise<void> {
  await downloadResumable(
    `/api/manifest/issue/${encodeURIComponent(issueNo.trim())}/original`,
    `${issueNo}-original.csv`,
  )
}
