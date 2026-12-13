import assert from 'node:assert/strict';
import {normalizeImageModel, normalizeImageToolParams} from './index.mjs';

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

console.log('Blender image model normalization: all assertions passed');
