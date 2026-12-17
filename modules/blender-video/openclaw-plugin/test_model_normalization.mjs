import assert from 'node:assert/strict';
import {
  extractBlenderPrompt,
  normalizeImageModel,
  normalizeImageToolParams,
  resolveBlenderAppDir,
} from './index.mjs';

assert.equal(normalizeImageModel('openai/gpt-image-2'), 'openai/cx/gpt-image-2');
assert.equal(normalizeImageModel('gpt-image-2'), 'openai/cx/gpt-image-2');
assert.equal(normalizeImageModel('openai/cx/gpt-image-2'), 'openai/cx/gpt-image-2');
assert.equal(normalizeImageModel('openai/dall-e-3'), 'openai/dall-e-3');

assert.deepEqual(
  normalizeImageToolParams('image_generate', {action: 'generate', model: 'openai/gpt-image-2'}),
  {action: 'generate', model: 'openai/cx/gpt-image-2'},
);
assert.deepEqual(
  normalizeImageToolParams('dispatch_action', {
    id: 'image_generate',
    args: {action: 'generate', model: 'gpt-image-2'},
  }),
  {
    id: 'image_generate',
    args: {action: 'generate', model: 'openai/cx/gpt-image-2'},
  },
);
assert.deepEqual(
  normalizeImageToolParams('openclaw:core:dispatch_action', {
    id: 'openclaw:core:image_generate',
    args: {model: 'openai/gpt-image-2'},
  }),
  {
    id: 'openclaw:core:image_generate',
    args: {model: 'openai/cx/gpt-image-2'},
  },
);
assert.equal(normalizeImageToolParams('dispatch_action', {id: 'image_generate', args: {action: 'status'}}), null);

// Command prompt parsing across OpenClaw ctx shapes (`args`, `commandBody`, `message.text`)
assert.equal(extractBlenderPrompt({args: 'Giới thiệu khóa học Python AI'}), 'Giới thiệu khóa học Python AI');
assert.equal(extractBlenderPrompt({commandBody: '/blendervideo@Blender_Alt_bot Tự động hóa 3D'}), 'Tự động hóa 3D');
assert.equal(extractBlenderPrompt({message: {text: 'vdblender Lộ trình học code'}}), 'Lộ trình học code');
assert.equal(extractBlenderPrompt({message: {text: '/blendervideo'}}), '');
assert.equal(extractBlenderPrompt({args: ''}), '');

// Config override resolution
assert.equal(
  resolveBlenderAppDir(
    {config: {plugins: {entries: {'blender-video': {config: {blenderVideoDir: '/custom/blender-dir'}}}}}},
    {},
  ),
  '/custom/blender-dir',
);

console.log('Blender image model normalization & command helpers: all assertions passed');
