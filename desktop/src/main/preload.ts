// Disable no-unused-vars, broken for spread args
/* eslint no-unused-vars: off */
import {
  contextBridge,
  ipcRenderer,
  IpcRendererEvent,
  webUtils,
} from 'electron';

export type Channels =
  | 'claim-daily-memory-review'
  | 'get-personalization-status'
  | 'get-observer-context'
  | 'search-observer-memory'
  | 'read-screen-history-image'
  | 'get-history-usage'
  | 'choose-history-service'
  | 'get-screen-history-settings'
  | 'set-screen-history-enabled'
  | 'screen-history-settings-changed'
  | 'save-active-preferences'
  | 'change-observer-insight'
  | 'get-personalization-center'
  | 'save-personalization-review-decision'
  | 'apply-personalization-review'
  | 'daily-memory-draft-applied'
  | 'daily-memory-draft-refresh'
  | 'answer-agent-permission'
  | 'revoke-agent-workspace'
  | 'list-command-approvals'
  | 'revoke-command-approval'
  | 'revoke-file-approval'
  | 'explain-tool-command'
  | 'curated-skills-changed'
  | 'skill-workshop-start'
  | 'skill-workshop-session'
  | 'skill-workshop-save'
  | 'skill-workshop-changed'
  | 'curated-skills-list'
  | 'curated-skills-reveal'
  | 'curated-skills-import'
  | 'token-usage'
  | 'token-usage-changed'
  | 'session-invite-accepted'
  | 'notification-response'
  | 'reveal-agent-reply'
  | 'set-chat-window-pinned'
  | 'get-chat-window-pin-state'
  | 'chat-window-pin-state'
  | 'view-agent-reply'
  | 'toggle-sleep'
  | 'session-invite-shown'
  | 'session-invite-revealed'
  | 'session-invite-response'
  | 'session-invite-clear'
  | 'session-invite-busy'
  | 'session-invite'
  | 'quit'
  | 'open-avatar-menu'
  | 'close-avatar-menu'
  | 'avatar-pointer-position'
  | 'avatar-pointer-drag'
  | 'avatar-pointer'
  | 'avatar-menu-visibility'
  | 'avatar-menu-size'
  | 'avatar-menu-painted'
  | 'avatar-menu-open'
  | 'avatar-menu-closed'
  | 'avatar-menu-action'
  | 'avatar-history-size'
  | 'avatar-history-pointer'
  | 'avatar-history-placement'
  | 'avatar-history-painted'
  | 'avatar-history-open'
  | 'avatar-history-closed'
  | 'avatar-history-close'
  | 'avatar-dragging'
  | 'avatar-bubble-state'
  | 'avatar-bubble-size'
  | 'avatar-bubble-pointer'
  | 'avatar-bubble-placement'
  | 'avatar-bubble-painted'
  | 'avatar-bubble-event'
  | 'agent-working'
  | 'agent-work-ended'
  | 'agent-reply-ready'
  | 'activity-history-changed'
  | 'pi-provider'
  | 'mcp-connections'
  | 'open-avatar-actions-menu'
  | 'quit-from-avatar'
  | 'proactive-suggestion-open-state'
  | 'fit-notification-height'
  | 'avatar-visibility-changed'
  | 'chat-suggestion'
  | 'reveal-chat-suggestion'
  | 'get-agent-workspace'
  | 'choose-agent-workspace'
  | 'get-agent-context-usage'
  | 'get-agent-context'
  | 'answer-agent-question'
  | 'stop-agent-run'
  | 'get-supported-modes'
  | 'get-system-permissions'
  | 'open-system-permissions'
  | 'close-chat-window'
  | 'quit-from-onboarding'
  | 'open-main-window'
  | 'close-main-window'
  | 'notification'
  | 'notification-hover-state'
  | 'set-notification-expanded'
  | 'observation-update'
  | 'system-suspend'
  | 'shell-show-item-in-finder'
  | 'download-benchmark-file'
  | 'get-benchmark-files'
  | 'select-chat-files'
  | 'select-directory'
  | 'select-file-or-directory'
  | 'set-user-id'
  | 'toggle-float-window'
  | 'float-window-state'
  | 'get-float-window-state'
  | 'get-chat-content-zoom-factor'
  | 'chat-content-zoom-factor'
  | 'open-chat-settings'
  // Proactive session flow
  | 'session-active'
  | 'show-session-setup'
  | 'session-setup-init'
  | 'proactive-session-confirmed'
  | 'proactive-session-end-confirmed'
  // Local chat (SessionChatView) — session context + user turns
  | 'session-init'
  | 'start-new-chat-session'
  | 'send-chat-message'
  | 'send-audio-message'
  | 'chat-stream-event'
  | 'get-chat-conversations'
  | 'save-chat-conversation'
  | 'resume-chat-conversation'
  // Hot-key screen capture → preview thumbnail in the chat input bar
  | 'hotkey-capture'
  // Full-display image preview shared by pending and sent chat attachments
  | 'open-image-preview'
  | 'image-preview'
  | 'image-preview-ready'
  | 'close-image-preview'
  | 'save-image-annotation'
  | 'image-annotation-saved'
  // Renderer → main: chat's hot-key listener is mounted; flush buffered captures
  | 'hotkey-capture-ready'
  // Onboarding
  | 'onboarding-complete'
  | 'model-configuration-complete'
  | 'hide-onboarding'
  | 'get-profile'
  | 'get-model-configuration'
  | 'get-service-health'
  | 'test-model-connection'
  | 'save-model-configuration'
  | 'set-chat-model'
  // Settings (post-onboarding profile edits)
  | 'save-profile'
  | 'update-settings'
  | 'update-avatar-visibility'
  // Long-term agent memory (view/edit)
  | 'get-memory'
  | 'save-memory'
  // Observation history
  | 'toggle-observation-history'
  | 'open-observation-history'
  | 'activity-history-visibility'
  | 'avatar-renderer-ready'
  // Activity panel hydrates persisted history from main on open
  | 'get-activity-history'
  | 'get-observation-inspector'
  // Persist an observation's proactive-support engagement + revealed content
  | 'activity-support-engaged'
  // Persist support content/rating independently of initial engagement
  | 'activity-support-rated'
  // Renderer asks main to resize the avatar window to fit current content
  | 'resize-avatar-window'
  // Tier 3: tutor guidance routed to bubble when webapp is hidden
  | 'tutor-notification'
  // Tier 2: user clicked "Help me with this" in the bubble
  | 'help-me-with-this'
  | 'open-notification-suggestion'
  // Instant suggestion: fetch the precomputed suggestion for an observation
  | 'get-instant-suggestion'
  // Instant suggestion: act on a revealed suggestion (copy / open tool)
  | 'suggestion-action'
  // Continue a suggestion in Coco's chat or pre-fill its composer
  | 'chat-about-suggestion'
  // Forwarded to webapp renderer to signal a help-request context
  | 'help-request'
  // Explicit user reaction (bubble engage/dismiss) → sensing /feedback
  | 'training-feedback'
  | 'get-coco-sleep-mode'
  | 'set-coco-sleep-mode'
  | 'coco-sleep-mode-changed'
  | 'get-wake-word-settings'
  | 'set-wake-word-settings'
  | 'wake-word-settings-changed'
  | 'wake-word-status'
  | 'wake-word-audio-frame'
  | 'onboarding-wake-word-detected'
  | 'wake-word-detected'
  | 'wake-word-detection-ack'
  | 'set-wake-word-capture-paused'
  | 'wake-word-capture-paused-changed'
  | 'wake-word-capture-status'
  | 'wake-word-capture-renderer-ready'
  | 'wake-word-capture-window-ready';

const electronHandler = {
  platform: process.platform,
  ipcRenderer: {
    sendMessage(channel: Channels, ...args: unknown[]) {
      ipcRenderer.send(channel, ...args);
    },
    on(channel: Channels, func: (...args: unknown[]) => void) {
      const subscription = (_event: IpcRendererEvent, ...args: unknown[]) =>
        func(...args);
      ipcRenderer.on(channel, subscription);

      return () => {
        ipcRenderer.removeListener(channel, subscription);
      };
    },
    once(channel: Channels, func: (...args: unknown[]) => void) {
      ipcRenderer.once(channel, (_event, ...args) => func(...args));
    },
    invoke(channel: Channels, ...args: unknown[]) {
      return ipcRenderer.invoke(channel, ...args);
    },
  },
  webUtils: {
    // Expose webUtils.getPathForFile to get the real file path in the renderer process
    // This is necessary because the File object in the browser/renderer does not expose the full path for security reasons
    getPathForFile: (file: File) => webUtils.getPathForFile(file),
  },
  benchmark: {
    downloadFile: (
      apiUrl: string,
      taskId: string,
      filename: string,
      workspaceDir: string,
    ) =>
      ipcRenderer.invoke('download-benchmark-file', {
        apiUrl,
        taskId,
        filename,
        workspaceDir,
      }),
    getFileList: (apiUrl: string, taskId: string) =>
      ipcRenderer.invoke('get-benchmark-files', { apiUrl, taskId }),
  },
  auth: {
    setUserId: (userId: string) => ipcRenderer.invoke('set-user-id', userId),
  },
  dialog: {
    selectFileOrDirectory: () => ipcRenderer.invoke('select-file-or-directory'),
  },
};

contextBridge.exposeInMainWorld('electron', electronHandler);

export type ElectronHandler = typeof electronHandler;
