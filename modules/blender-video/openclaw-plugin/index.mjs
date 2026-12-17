import fsSync from 'node:fs';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';
const aliases=/^\/?(?:blendervideo|vdblender|blender)(?:@[A-Za-z0-9_]+)?(?:\s+([\s\S]+))?$/i;
const bareCmd=/^\/?(?:blendervideo|vdblender|blender)(?:@[A-Za-z0-9_]+)?$/i;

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

export function extractBlenderPrompt(ctx){
  if(typeof ctx?.args==='string'){
    const rawArgs=ctx.args.trim();
    if(rawArgs){
      if(bareCmd.test(rawArgs)) return '';
      const mArg=rawArgs.match(aliases);
      return (mArg?mArg[1]||'' : rawArgs).trim();
    }
  }
  const text=String(ctx?.commandBody||ctx?.message?.text||ctx?.text||'').trim();
  if(!text||bareCmd.test(text)) return '';
  const m=text.match(aliases);
  return (m?.[1]||'').trim();
}

export function resolveBlenderAppDir(ctx, api){
  const explicit=
    ctx?.config?.plugins?.entries?.['blender-video']?.config?.blenderVideoDir||
    api?.pluginConfig?.blenderVideoDir||
    process.env.EMTROLY_BLENDER_VIDEO_DIR;
  if(explicit&&String(explicit).trim()) return String(explicit).trim();
  if(process.platform==='win32'){
    const local=process.env.LOCALAPPDATA||path.join(os.homedir(),'AppData','Local');
    return path.join(local,'EmTroLy','Apps','blender-video');
  }
  const unixDir=path.join(os.homedir(),'.local','share','installer_emtroly','apps','blender-video');
  const legacyDir=path.join(os.homedir(),'EmTroLy','Apps','blender-video');
  if(!fsSync.existsSync(path.join(unixDir,'blender_app','cli.py'))&&fsSync.existsSync(path.join(legacyDir,'blender_app','cli.py'))){
    return legacyDir;
  }
  return unixDir;
}

export function resolvePythonBin(){
  const envPy=(process.env.PYTHON||'').trim();
  if(envPy&&!/windowsapps[\\/]/i.test(envPy)) return envPy;
  if(process.platform==='win32'){
    const cands=[];
    const local=process.env.LOCALAPPDATA||path.join(os.homedir(),'AppData','Local');
    cands.push(
      path.join(local,'MemberInstaller','dependencies','python313','python.exe'),
      path.join(local,'MemberInstaller','dependencies','python312','python.exe'),
    );
    for(const base of [path.join(local,'Programs','Python'), process.env.ProgramFiles||'']){
      if(base&&fsSync.existsSync(base)){
        try{
          const dirs=fsSync.readdirSync(base).filter(n=>/^Python3\d+$/i.test(n)).sort().reverse();
          for(const d of dirs) cands.push(path.join(base,d,'python.exe'));
        }catch{}
      }
    }
    for(const p of (process.env.PATH||'').split(path.delimiter)){
      if(p&&!/windowsapps/i.test(p)) cands.push(path.join(p,'python.exe'));
    }
    for(const c of cands){
      if(c&&!/windowsapps[\\/]/i.test(c)&&fsSync.existsSync(c)) return c;
    }
    return 'python';
  }
  const unixDeps=path.join(os.homedir(),'.local','share','installer_emtroly','dependencies');
  if(fsSync.existsSync(unixDeps)){
    try{
      const dirs=fsSync.readdirSync(unixDeps).filter(n=>/^python/i.test(n)).sort().reverse();
      for(const d of dirs){
        const cand=path.join(unixDeps,d,'bin','python3');
        if(fsSync.existsSync(cand)) return cand;
      }
    }catch{}
  }
  for(const cand of ['/opt/homebrew/bin/python3','/usr/local/bin/python3','/usr/bin/python3']){
    if(fsSync.existsSync(cand)) return cand;
  }
  return 'python3';
}

export default function register(api){
  api.on('before_tool_call',(event,ctx)=>{
    const agentId=String(ctx?.agentId||event?.agentId||'').trim();
    if(agentId!=='blender-video-creator') return;
    const params=normalizeImageToolParams(String(event?.toolName||''),event?.params);
    return params?{params}:undefined;
  },{matcher:['image_generate','openclaw:core:image_generate','dispatch_action','openclaw:core:dispatch_action'],priority:1000,timeoutMs:5000});

  api.registerCommand({name:'blendervideo', aliases:['vdblender','blender'], description:'Dựng video 3D Studio Full HD bằng Blender EEVEE', async handler(ctx){
    const prompt=extractBlenderPrompt(ctx);
    const input=ctx?.media?.[0]?.path||ctx?.attachments?.[0]?.path||'';
    if(!input&&!prompt){
      return {text:'🎬 Blender 3D Studio Pro — Gõ `/blendervideo <chủ đề>` để dựng video 3D mới (kèm giọng Quang Huy, BGM & phụ đề Karaoke), hoặc đính kèm video/ảnh rồi nhắn `/blendervideo` để đưa lên sân khấu 3D Monolith nhé!'};
    }
    const appDir=resolveBlenderAppDir(ctx,api);
    const cli=path.join(appDir,'blender_app','cli.py');
    const out=path.join(appDir,'output',`blendervideo-${Date.now()}.mp4`);
    await fs.mkdir(path.dirname(out),{recursive:true});
    const cliArgs=['-X','utf8',cli,'--output',out,'--duration','12','--approved'];
    if(input){
      const isImg=/\.(?:png|jpe?g|webp|bmp)$/i.test(input);
      cliArgs.push(isImg?'--input-image':'--input-video', input);
    }
    if(prompt) cliArgs.push('--prompt', prompt);
    const pyBin=resolvePythonBin();
    await new Promise((resolve,reject)=>{
      const p=spawn(pyBin,cliArgs,{
        stdio:'ignore',
        windowsHide:true,
        env:{...process.env,PYTHONUTF8:'1',PYTHONIOENCODING:'utf-8'},
      });
      p.on('exit',c=>c?reject(new Error(`render ${c}`)):resolve());
      p.on('error',reject);
    });
    return {text:`Đã dựng xong video 3D Blender Studio Full HD${prompt?` về chủ đề: ${prompt}`:''}.`,media:[out]};
  }});
}
