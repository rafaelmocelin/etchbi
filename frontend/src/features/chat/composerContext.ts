import { createContext, useContext } from 'react'

import type { AddToReportRef } from '@/features/chat/api'

/** What a composer chip (the artifact menu) can do through the chat it sits in. */
export interface ChatComposerApi {
  /** Send the "add this to the report" chat message through the normal send path. */
  sendAddToReport: (text: string, ref: AddToReportRef) => void
  /** A turn is streaming; a new message cannot start. */
  isStreaming: boolean
}

/** Provided by `ChatPage` around its composer; `null` outside a chat. */
export const ChatComposerContext = createContext<ChatComposerApi | null>(null)

export function useChatComposer(): ChatComposerApi | null {
  return useContext(ChatComposerContext)
}
