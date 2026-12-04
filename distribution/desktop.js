"use strict";
// This file is included only in the Windows desktop package.
document.addEventListener("DOMContentLoaded", () => {
  const tools = document.querySelector("#tools .tool-body");
  const dialog = document.createElement("dialog");
  dialog.setAttribute("aria-labelledby", "workFolderTitle");
  dialog.id = "workFolderDialog";
  dialog.innerHTML = `<form id="workFolderForm">
    <div class="section-head"><h2 id="workFolderTitle">작업 폴더 선택</h2><button id="workFolderCancel" type="button">닫기</button></div>
    <p>새 도면과 승인 기록을 이 폴더에 저장합니다. 폴더를 바꾸면 해당 현장의 최근 도면을 엽니다.</p>
    <label for="workFolderInput">작업 폴더 전체 경로</label>
    <input id="workFolderInput" type="text" required autofocus autocomplete="off">
    <div class="actions"><button id="workFolderBrowse" type="button">폴더 찾아보기</button><button id="workFolderDefault" type="button">기본 위치 사용</button></div>
    <p id="workFolderFeedback" role="status"></p><button id="workFolderApply" class="primary" type="submit">이 폴더 사용</button>
  </form>`;
  document.body.append(dialog);
  const intro = document.createElement("div");
  intro.className = "desktop-work-folder";
  intro.innerHTML = '<p id="workFolderCurrent"></p><button id="workFolderOpen" type="button">작업 폴더 선택</button>';
  document.querySelector("#upload").append(intro);
  const change = document.createElement("button");
  change.type = "button"; change.id = "workFolderChange"; change.textContent = "작업 폴더 변경";
  tools.prepend(change);
  const activeFolder = document.createElement("button");
  activeFolder.id = "desktopActiveFolder";
  activeFolder.type = "button";
  activeFolder.hidden = true;
  document.querySelector(".workspace-head").insertBefore(activeFolder, document.getElementById("replace"));
  const get = id => document.getElementById(id);
  let workspace;
  async function openWorkspace() {
    const input = get("workFolderInput");
    const initialPath = workspace?.path || "";
    input.value = initialPath;
    if (!dialog.open) dialog.showModal();
    get("workFolderFeedback").textContent = "";
    try {
      workspace = await (await request("/api/local-workspace")).json();
      if (input.value === initialPath) input.value = workspace.path;
      get("workFolderFeedback").textContent = workspace.error;
    } catch (error) {
      get("workFolderFeedback").textContent = error.message;
    }
  }
  function waiting(value) {
    for (const item of get("workFolderForm").elements) item.disabled = value;
  }
  async function workspacePost(path, body) {
    const response = await request(path, {method:"POST", headers:{"X-Takeoff-Action":"workspace", "Content-Type":"application/json"}, body});
    return response.json();
  }
  get("workFolderOpen").onclick = change.onclick = activeFolder.onclick = openWorkspace;
  get("workFolderCancel").onclick = () => dialog.close();
  get("workFolderDefault").onclick = () => {
    if (workspace) get("workFolderInput").value = workspace.defaultPath;
  };
  get("workFolderBrowse").onclick = async () => {
    waiting(true);
    try {
      const result = await workspacePost("/api/local-workspace-picker");
      if (result.path) get("workFolderInput").value = result.path;
    } catch (error) {
      get("workFolderFeedback").textContent = error.message;
    } finally { waiting(false); }
  };
  get("workFolderForm").onsubmit = async event => {
    event.preventDefault();
    waiting(true);
    try {
      const info = await workspacePost("/api/local-workspace", JSON.stringify({path:get("workFolderInput").value.trim()}));
      location.replace(info.recentProject ? "/?project=" + encodeURIComponent(info.recentProject) : "/");
    } catch (error) {
      get("workFolderFeedback").textContent = error.message;
    } finally { waiting(false); }
  };
  request("/api/local-workspace").then(response => response.json()).then(info => {
    workspace = info;
    get("workFolderCurrent").textContent = "작업 폴더 · " + info.path;
    const folderName = info.path.split(/[\\/]/).filter(Boolean).pop() || info.path;
    activeFolder.textContent = "작업 폴더 · " + folderName;
    activeFolder.title = info.path;
    activeFolder.setAttribute("aria-label", "작업 폴더 변경 · " + info.path);
    activeFolder.hidden = false;
    if (!info.available) openWorkspace();
  }).catch(error => { get("workFolderCurrent").textContent = error.message; });
  const recent = document.createElement("details");
  const title = document.createElement("summary");
  title.textContent = "최근 프로젝트";
  const projects = document.createElement("ul");
  recent.append(title, projects);
  recent.ontoggle = async () => {
    if (!recent.open) return;
    try {
      const response = await fetch("/api/local-projects");
      if (!response.ok) throw new Error();
      const entries = await response.json();
      projects.replaceChildren();
      for (const [id, name] of entries) {
        const row = document.createElement("li");
        const link = document.createElement("a");
        link.href = "/?project=" + encodeURIComponent(id);
        link.textContent = name;
        row.append(link);
        projects.append(row);
      }
      if (!entries.length) projects.textContent = "저장한 프로젝트가 없습니다.";
    } catch {
      projects.textContent = "프로젝트 목록을 열 수 없습니다.";
    }
  };
  const quit = document.createElement("button");
  quit.type = "button";
  quit.textContent = "실행기 종료";
  quit.onclick = async () => {
    if (!window.confirm("적산 실행기를 종료할까요? 저장한 프로젝트는 다음 실행 때 열 수 있습니다.")) return;
    try {
      const response = await fetch("/api/local-exit", {method:"POST", headers:{"X-Takeoff-Action":"exit"}});
      if (!response.ok) throw new Error();
      const heading = document.createElement("h1");
      heading.textContent = "적산 실행기를 종료했습니다.";
      document.querySelector("main").hidden = true;
      document.body.append(heading);
      document.querySelector("header").hidden = true;
    } catch {
      window.alert("실행기를 종료하지 못했습니다. 다시 시도하세요.");
    }
  };
  tools.append(recent, quit);
});
