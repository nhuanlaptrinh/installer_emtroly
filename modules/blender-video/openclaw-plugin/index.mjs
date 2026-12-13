import fs from 'node:fs/promises';
import path from 'node:path';
import {spawn} from 'node:child_process';
const aliases=/^\/?(?:blendervideo|vdblender|blender)(?:\s+([\s\S]+))?$/i;

// The image provider is OpenAI-compatible, but its upstream model id includes
// the `cx/` namespace. Normalize the common shorthand before OpenClaw routes
// the call to the public OpenAI provider.
export function normalizeImageModel(model){
  const value=typeof model==='string'?model.trim():'';
  if(!value) return model;
  if(value==='gpt-image-2'||value==='openai/gpt-image-2') return 'openai/cx/gpt-image-2';
  return value;
}

export function normalizeImageToolParams(toolName, params){
  if(!params||typeof params!=='object') return null;
  const isImageTool=toolName==='image_generate'||toolName==='openclaw:core:image_generate';
  if(isImageTool){
    const model=normalizeImageModel(params.model);
    return model===params.model?null:{...params,model};
  }
  if(toolName!=='dispatch_action'&&toolName!=='openclaw:core:dispatch_action') return null;
  const actionId=String(params.id||params.tool||'').trim();
  if(actionId!=='image_generate'&&actionId!=='openclaw:core:image_generate') return null;
  const args=params.args;
  if(!args||typeof args!=='object') return null;
  const model=normalizeImageModel(args.model);
  return model===args.model?null:{...params,args:{...args,model}};
}

export default function register(api){
  api.on('before_tool_call',(event,ctx)=>{
    const agentId=String(ctx?.agentId||event?.agentId||'').trim();
    if(agentId!=='blender-video-creator') return;
    const params=normalizeImageToolParams(String(event?.toolName||''),event?.params);
    return params?{params}:undefined;
  },{matcher:['image_generate','openclaw:core:image_generate','dispatch_action','openclaw:core:dispatch_action'],priority:1000,timeoutMs:5000});

  api.registerCommand({name:'blendervideo', aliases:['vdblender','blender'], description:'Dựng video 10 giây bằng Blender', async handler(ctx){
    const text=String(ctx?.message?.text||ctx?.text||'').trim(); const m=text.match(aliases); const prompt=m?.[1]||'';
    const input=ctx?.media?.[0]?.path||ctx?.attachments?.[0]?.path;
    if(!input) return {text:'Anh gửi kèm một video người thật rồi nhắn /blendervideo nhé.'};
    const local=process.env.LOCALAPPDATA||process.env.HOME; const cli=path.join(local,'EmTroLy','Apps','blender-video','blender_app','cli.py');
    const out=path.join(local,'EmTroLy','Apps','blender-video','output',`blendervideo-${Date.now()}.mp4`); await fs.mkdir(path.dirname(out),{recursive:true});
    await new Promise((resolve,reject)=>{const p=spawn(process.env.PYTHON||'python',[cli,'--input-video',input,'--output',out,'--duration','10'],{stdio:'ignore'});p.on('exit',c=>c?reject(new Error(`render ${c}`)):resolve());p.on('error',reject)});
    return {text:`Đã dựng xong video Blender${prompt?` về chủ đề ${prompt}`:''}.`,media:[out]};
  }});
}
