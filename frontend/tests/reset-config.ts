import type { APIRequestContext } from '@playwright/test';

const defaults = {
  general: {
    approvalMode: 'ask',
    defaultModel: '',
    workdir: '',
    showToolCalls: 'compact',
    notifications: true,
    windowLayout: 'standard',
  },
  appearance: {
    theme: 'light',
    uiScale: 100,
    chatTextSize: 110,
    glass: 'tint',
    reducedMotion: 'system',
    hud: false,
  },
  profiles: {
    profiles: [
      {
        id: 'default',
        name: 'Default',
        description: '默认工作配置',
        model: '',
        approvalMode: 'ask',
        soul: '# SOUL.md\n\n你是一个可靠、直接、尊重边界的智能体。',
        isDefault: true,
        createdAt: '2026-01-01T00:00:00.000Z',
      },
    ],
    activeProfileId: 'default',
  },
  shortcuts: { pins: [] },
  capabilities: { 'skills.disabled': [], 'plugins.disabled': [] },
  mcp: { servers: [] },
};

export async function resetConfig(request: APIRequestContext) {
  for (const [category, values] of Object.entries(defaults)) {
    await request.put(`/v1/config/${category}`, {
      data: values,
      headers: { Authorization: 'Bearer workspace-test-token' },
    });
  }
}
