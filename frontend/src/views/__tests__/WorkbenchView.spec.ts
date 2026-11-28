import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import WorkbenchView from '@/views/WorkbenchView.vue'
import type { IssueBoard } from '@/api/backend-service'

const board: IssueBoard = {
  签发号: 'M7',
  舱单编号: 4,
  航次编号: '4',
  靠港编号: 'M7-PC1',
  签发时间: '2026-11-28T04:51:10',
  件数合计: 10,
  吨位合计: 50,
  货票: [
    {
      货票号: 'A', 货物编号: 4, 货物品名: '钢卷', 托运方: '华东金属', 件数: 4,
      卸货港: '上海港', 补卸凭据号: '', 凭据状态: '', 卸货确认时间: '',
      交接结论: '待理货回执', 可交付: false, 已交接: false,
    },
    {
      货票号: 'B', 货物编号: 5, 货物品名: '纸浆', 托运方: '远东纸业', 件数: 6,
      卸货港: '上海港', 补卸凭据号: 'BD-M7-B', 凭据状态: '待核销',
      卸货确认时间: '2026-11-28T04:49:48', 交接结论: '可交付', 可交付: true, 已交接: false,
    },
  ],
  可交付货票: [],
  待理货货票: [],
  已交接货票: [],
  理货齐套: false,
  可交付件数: 6,
  待理货件数: 4,
  message: '本次可先交付 B票 6件；A票 4件仍在等理货回执，本次理货尚未齐套。原件 M7 始终为 10 件，与签发时一致，不因后续补卸或交接改变。',
  next_step: '继续原申请：保留 M7 原件；A票 4件的理货回执确认卸货后，系统会在同一原件下生成补卸凭据，再回货物登记做交接核销，无需重新签发舱单或重复下载。',
  same_port_call_guard: '只接受签发号 M7、航次 4、靠港 M7-PC1 的补卸凭据；其它航次的卸货凭据不能核销本次交接。',
}

const listEntries = vi.fn()
const runAction = vi.fn()
const loadIssueBoard = vi.fn()
const downloadOriginal = vi.fn()

vi.mock('@/api/backend-service', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/backend-service')>()
  return {
    ...actual,
    listEntries: (...args: unknown[]) => listEntries(...args),
    runAction: (...args: unknown[]) => runAction(...args),
    loadIssueBoard: (...args: unknown[]) => loadIssueBoard(...args),
    downloadOriginal: (...args: unknown[]) => downloadOriginal(...args),
    createEntry: vi.fn(),
    downloadEntries: vi.fn(),
  }
})

function mountView(moduleKey: string) {
  return mount(WorkbenchView, { props: { moduleKey } })
}

describe('舱单页原件核对面板', () => {
  beforeEach(() => {
    listEntries.mockReset()
    runAction.mockReset()
    loadIssueBoard.mockReset()
    downloadOriginal.mockReset()
    listEntries.mockResolvedValue({
      items: [{
        id: 4, status: '已签发', pending: false, abnormal: false,
        航次编号: '4', 货物清单: 'A票4件；B票6件', 托运方汇总: '华东金属、远东纸业',
        件数合计: '10', 吨位合计: '50', 编制日期: '2026-11-29', 签发人员: '港代理',
        备注说明: '', 签发号: 'M7', 靠港编号: 'M7-PC1',
      }],
      total: 1, page: 1, size: 20,
    })
    loadIssueBoard.mockResolvedValue(board)
  })

  it('展示 M7 可先交付 B、A 等理货，且原件仍为 10 件', async () => {
    const wrapper = mountView('manifest')
    await flushPromises()

    expect(loadIssueBoard).toHaveBeenCalledWith('M7')
    expect(wrapper.get('[data-testid="issue-message"]').text()).toContain('本次可先交付 B票 6件')
    expect(wrapper.get('[data-testid="issue-message"]').text()).toContain('A票 4件仍在等理货回执')
    expect(wrapper.get('.issue-total').text()).toContain('原件 10 件')
    expect(wrapper.get('[data-testid="issue-ticket-B"]').text()).toContain('BD-M7-B')
    expect(wrapper.get('[data-testid="issue-ticket-B"]').text()).toContain('可交付')
    expect(wrapper.get('[data-testid="issue-ticket-A"]').text()).toContain('待理货回执')
    expect(wrapper.get('[data-testid="issue-next"]').text()).toContain('继续原申请')
    expect(wrapper.text()).toContain('其它航次的卸货凭据不能核销本次交接')
  })

  it('带 Range 续传的原件下载按钮绑定签发号', async () => {
    const wrapper = mountView('manifest')
    await flushPromises()
    await wrapper.get('[data-testid="download-original"]').trigger('click')
    expect(downloadOriginal).toHaveBeenCalledWith('M7')
  })
})

describe('货物登记交接核销', () => {
  beforeEach(() => {
    listEntries.mockReset()
    runAction.mockReset()
    loadIssueBoard.mockReset()
    listEntries.mockResolvedValue({
      items: [{
        id: 5, status: '已卸货', pending: false, abnormal: false,
        货物品名: '纸浆', 托运方: '远东纸业', 件数: '6', 总吨数: '30',
        装载航次: '4', 装货港: '宁波港', 卸货港: '上海港', 备注说明: '',
        货票号: 'B', 关联签发号: 'M7', 补卸凭据号: 'BD-M7-B', 交接状态: '待核销',
      }],
      total: 1, page: 1, size: 20,
    })
    loadIssueBoard.mockResolvedValue(board)
  })

  it('预填签发号和凭据号，提交时一并传给核销动作', async () => {
    runAction.mockResolvedValue({ ok: true, message: '交接核销成功' })
    const wrapper = mountView('cargo')
    await flushPromises()

    await wrapper.get('[data-testid="action-5-交接核销"]').trigger('click')
    const issue = wrapper.get('[data-testid="handover-issue"]').element as HTMLInputElement
    const voucher = wrapper.get('[data-testid="handover-voucher"]').element as HTMLInputElement
    expect(issue.value).toBe('M7')
    expect(voucher.value).toBe('BD-M7-B')

    await wrapper.get('[data-testid="submit-handover"]').trigger('submit')
    await flushPromises()

    expect(runAction).toHaveBeenCalledWith(
      'cargo', 5, '交接核销', expect.stringContaining('签发号=M7 凭据号=BD-M7-B'),
    )
  })
})
