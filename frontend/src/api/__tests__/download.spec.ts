import { describe, expect, it, vi } from 'vitest'

/**
 * 断点续传的字节拼接：模拟第一次下载在 40 字节处断线，
 * 第二次请求带 Range 续传，拼出来的内容必须和一次完整下载完全一致。
 */
describe('可续传下载', () => {
  it('断线后用 Range 续传，拼接结果与完整文件一致', async () => {
    const content = new TextEncoder().encode('id,字段\n1,原件M7 10件\n2,补卸凭据BD-M7-B\n')
    const total = content.byteLength
    const encoder = new TextEncoder()

    const calls: Array<Record<string, string>> = []
    let serve = 0

    vi.stubGlobal('fetch', async (_url: string, init?: RequestInit) => {
      const headers = (init?.headers ?? {}) as Record<string, string>
      calls.push(headers)
      if (serve === 0) {
        serve += 1
        // 第一次只吐出一半就断线
        const half = content.slice(0, Math.floor(total / 2))
        let pullCount = 0
        const stream = new ReadableStream({
          pull(controller) {
            if (pullCount === 0) {
              pullCount += 1
              controller.enqueue(half)
              return
            }
            controller.error(new Error('网络中断'))
          },
        })
        return new Response(stream, {
          status: 200,
          headers: { ETag: '"v1"', 'Content-Length': String(total) },
        })
      }
      const start = Number(/bytes=(\d+)-/.exec(headers.Range ?? '')?.[1] ?? 0)
      const slice = content.slice(start)
      return new Response(slice, {
        status: 206,
        headers: {
          ETag: '"v1"',
          'Content-Range': `bytes ${start}-${total - 1}/${total}`,
          'Content-Length': String(slice.byteLength),
        },
      })
    })

    const { downloadEntries } = await import('@/api/backend-service')
    const blobs: Blob[] = []
    const createObjectURL = vi.fn((blob: Blob) => {
      blobs.push(blob)
      return 'blob:mock'
    })
    vi.stubGlobal('URL', { ...URL, createObjectURL, revokeObjectURL: vi.fn() })
    const click = vi.fn()
    vi.spyOn(document.body, 'appendChild').mockImplementation((node) => node)
    vi.spyOn(document.body, 'removeChild').mockImplementation((node) => node)
    vi.spyOn(document, 'createElement').mockReturnValue({
      set href(_value: string) {},
      set download(_value: string) {},
      click,
    } as unknown as HTMLAnchorElement)

    await downloadEntries('manifest', {})

    expect(calls).toHaveLength(2)
    expect(calls[1].Range).toBe(`bytes=${Math.floor(total / 2)}-`)
    expect(calls[1]['If-Range']).toBe('"v1"')
    const got = [...new Uint8Array(await blobs[0].arrayBuffer())]
    expect(got).toEqual([...content])
    expect(click).toHaveBeenCalled()
    vi.unstubAllGlobals()
  })

  it('服务端 ETag 变了就丢弃旧片段从头重取', async () => {
    const content = new TextEncoder().encode('签发号,件数\nM7,10\n')
    const total = content.byteLength
    let serve = 0
    vi.stubGlobal('fetch', async () => {
      serve += 1
      if (serve === 1) {
        let pullCount = 0
        const stream = new ReadableStream({
          pull(controller) {
            if (pullCount === 0) {
              pullCount += 1
              controller.enqueue(content.slice(0, 5))
              return
            }
            controller.error(new Error('网络中断'))
          },
        })
        return new Response(stream, {
          status: 200,
          headers: { ETag: '"v1"', 'Content-Length': String(total) },
        })
      }
      // 内容已变化：服务端忽略 Range，返回 200 全量
      return new Response(content, {
        status: 200,
        headers: { ETag: '"v2"', 'Content-Length': String(total) },
      })
    })

    const { downloadEntries } = await import('@/api/backend-service')
    const blobs: Blob[] = []
    vi.stubGlobal('URL', {
      ...URL,
      createObjectURL: vi.fn((blob: Blob) => {
        blobs.push(blob)
        return 'blob:mock'
      }),
      revokeObjectURL: vi.fn(),
    })
    vi.spyOn(document.body, 'appendChild').mockImplementation((node) => node)
    vi.spyOn(document.body, 'removeChild').mockImplementation((node) => node)
    vi.spyOn(document, 'createElement').mockReturnValue({
      set href(_value: string) {},
      set download(_value: string) {},
      click: vi.fn(),
    } as unknown as HTMLAnchorElement)

    await downloadEntries('manifest', {})
    expect([...new Uint8Array(await blobs[0].arrayBuffer())]).toEqual([...content])
    vi.unstubAllGlobals()
  })
})
