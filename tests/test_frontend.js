const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

// Run the actual browser script with minimal DOM stubs, no CDN or browser dependency.
async function exportFlow({status=200, type="text/csv; charset=utf-8", action="/"}={}) {
  const state = {requests:[], clicked:0, prevented:0, busy:false};
  let ready, submit;
  const button = {disabled:false};
  const feedback = {hidden:true,textContent:"",classList:{toggle(){}}};
  const form = {
    dataset:{download:"report.csv"},
    action:{name:"action",value:"bi_csv"}, // HTML named control shadows the action property.
    getAttribute(name){return name==="action"?action:null;},
    querySelector(selector){return selector===".download-feedback"?feedback:button;},
    setAttribute(){state.busy=true;},removeAttribute(){state.busy=false;},
    addEventListener(event,fn){if(event==="submit")submit=fn;}
  };
  const document = {
    addEventListener(event,fn){if(event==="DOMContentLoaded")ready=fn;},
    getElementById(){return null;},
    querySelector(){return null;},
    querySelectorAll(selector){return selector==="form[data-download]"?[form]:[];},
    documentElement:{scrollHeight:100,clientHeight:100},
    createElement(){return {click(){state.clicked++;state.filename=this.download;},remove(){}};},
    body:{appendChild(){}}
  };
  const fetch = async(url,options)=>{
    state.requests.push({url,method:options.method,credentials:options.credentials});
    return {status,ok:status>=200&&status<300,
      headers:{get:()=>type},blob:async()=>({csv:true})};
  };
  const URL = {createObjectURL:()=> "blob:sample",revokeObjectURL(){}};
  const window = {fetch,URL,location:{pathname:"/"},matchMedia:()=>({matches:false}),scrollY:0,
    addEventListener(){},scrollTo(){}};
  const sandbox={document,window,fetch,URL,FormData:class {constructor(value){assert.equal(value,form);}},
    sessionStorage:{getItem:()=>null,removeItem(){}},setTimeout:()=>0,requestAnimationFrame:()=>0};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,"../static/js/script.js"),"utf8"),sandbox);
  ready();
  await submit({preventDefault(){state.prevented++;}});
  return {state,feedback,button};
}

test("CSV export submits to the real form action despite a hidden action field",async()=>{
  const {state,feedback,button}=await exportFlow();
  assert.deepEqual(state.requests,[{url:"/",method:"POST",credentials:"same-origin"}]);
  assert.equal(state.clicked,1);
  assert.equal(state.filename,"report.csv");
  assert.match(feedback.textContent,/Check your downloads/);
  assert.equal(button.disabled,false);
  assert.equal(state.busy,false);
});

test("CSV export keeps error feedback in the dashboard",async()=>{
  const {state,feedback,button}=await exportFlow({status:429,type:"text/html"});
  assert.equal(state.clicked,0);
  assert.match(feedback.textContent,/Too many requests/);
  assert.equal(button.disabled,false);
});

test("No explicit action uses the current path, not the named hidden input",async()=>{
  const {state}=await exportFlow({action:null});
  assert.equal(state.requests[0].url,"/");
});
