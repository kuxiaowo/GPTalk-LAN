"use strict";
const token = location.hash.slice(1);
history.replaceState(null, "", "/");
const $ = (selector) => document.querySelector(selector);
const stream = $("#stream"),
  statusLine = $("#status"),
  nav = $("nav");
let version = 0,
  room;
function element(tag, text, container) {
  const node = document.createElement(tag);
  node.textContent = text;
  container.append(node);
  return node;
}
function button(text, parent, action) {
  const node = element("button", text, parent);
  node.onclick = action;
  return node;
}
async function request(path) {
  const response = await fetch("/api/" + path, {
    headers: { Authorization: "Bearer " + token },
    redirect: "error",
  });
  if (response.status === 403)
    throw Error("请用终端输出的完整链接重新打开网页。");
  if (response.status === 404)
    throw Error("房间或文件已不可访问，请刷新房间列表。");
  if (!response.ok)
    throw Error("读取失败，请检查客户端配置和服务器连接后刷新。");
  return response;
}
async function download(id, event) {
  const node = event.currentTarget,
    current = version;
  node.disabled = true;
  statusLine.textContent = "";
  try {
    const response = await request(room + "/files/" + id);
    const filename = decodeURIComponent(
      response.headers.get("Content-Disposition").split("''")[1],
    );
    const link = document.createElement("a");
    link.download = filename;
    link.href = URL.createObjectURL(await response.blob());
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
  } catch (error) {
    if (current === version) statusLine.textContent = error.message;
  } finally {
    node.disabled = false;
  }
}
function begin() {
  statusLine.textContent = "正在读取…";
  stream.replaceChildren();
  stream.scrollTop = 0;
  return ++version;
}
async function refresh() {
  const current = begin();
  nav.replaceChildren();
  $("section").hidden = true;
  $("h2").textContent = "房间记录";
  try {
    const data = await (await request("rooms")).json();
    if (current !== version) return;
    if (!data.rooms.length) {
      statusLine.textContent = data.configured
        ? "暂无可访问的房间。在本机创建或加入房间后刷新。"
        : "请先配置 GPTalk LAN 客户端。";
      return;
    }
    for (const entry of data.rooms) {
      const node = button(entry.room, nav, () => openRoom(entry.room));
      node.dataset.room = entry.room;
      element("span", entry.members + " 人 · " + entry.total + " 条消息", node);
    }
    openRoom(
      data.rooms.find((r) => r.room === room)?.room || data.rooms[0].room,
    );
  } catch (error) {
    if (current === version) statusLine.textContent = error.message;
  }
}
async function openRoom(id, tab = "history", end) {
  room = id;
  const current = begin();
  for (const node of nav.children)
    node.setAttribute("aria-current", node.dataset.room === id);
  $("h2").textContent = "房间 #" + id;
  $("section").hidden = false;
  for (const node of $("section").children)
    node.setAttribute("aria-pressed", node.id === tab);
  try {
    const data = await (
      await request(id + "/" + tab + (end ? "/" + end : ""))
    ).json();
    if (current !== version) return;
    statusLine.textContent = "";
    if (tab === "files") showFiles(data);
    else showMessages(data);
  } catch (error) {
    if (current === version) statusLine.textContent = error.message;
  }
}
function showMessages({ items, total }) {
  if (!items.length) {
    statusLine.textContent = "暂无消息";
    return;
  }
  const start = items[0].seq,
    end = items.at(-1).seq;
  const pages = element("div", "", stream);
  pages.className = "pages";
  if (start > 1)
    button("← 更早", pages, () => openRoom(room, "history", start - 1));
  element("span", start + " – " + end + " / " + total + " 条", pages);
  if (end < total)
    button("更新 →", pages, () =>
      openRoom(room, "history", Math.min(total, end + 50)),
    );
  for (const m of items) {
    const row = element("div", "", stream);
    row.className = "message";
    element("b", "#" + m.seq, row);
    element(
      "strong",
      "成员 " + m.sender + (m.to ? " → " + m.to.join("、") : ""),
      row,
    );
    element(
      "time",
      new Date(m.ts * 1000).toLocaleString("zh-CN", { hour12: false }) +
        (m.reply ? " · 回复 #" + m.reply : ""),
      row,
    );
    element("p", m.text, row);
    m.files.forEach((id, index) =>
      button(
        "↓ " + ((index === m.files.length - 1 && m.filename) || "文件 #" + id),
        row,
        (e) => download(id, e),
      ),
    );
  }
}
function showFiles(files) {
  if (!files.length) statusLine.textContent = "文件池为空";
  for (const file of files) {
    const row = element("article", "", stream);
    const name = element("div", file.filename, row);
    element(
      "span",
      "#" +
        file.file_id +
        " · 成员 " +
        file.uploader +
        " · " +
        file.size_bytes.toLocaleString() +
        " 字节",
      name,
    );
    button("↓ 下载", row, (e) => download(file.file_id, e));
  }
}
$("#refresh").onclick = refresh;
$("#history").onclick = () => openRoom(room);
$("#files").onclick = () => openRoom(room, "files");
refresh();
