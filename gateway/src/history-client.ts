// 在原版 History 内补充商户流水。原版详情仍由原组件加载，资源错误及重试入口保留。
export function historyClient() {
  if (typeof document === "undefined") return;
  const zh = /^zh/i.test(
    new URL(location.href).searchParams.get("l") ||
      document.documentElement.lang ||
      navigator.language,
  );
  const label = (en: string, cn: string) => (zh ? cn : en);
  const rows = new Map<string, any>();
  let selected = "",
    win: number | null = null,
    profit: number | null = null,
    adjustment: number | null = null,
    unverified = false,
    summary: any = null,
    dialog: HTMLElement | null = null,
    warning: HTMLElement | null = null;
  const el = (tag: string, text?: string) => {
    const e = document.createElement(tag);
    if (text !== undefined) e.textContent = text;
    return e;
  };
  const button = (text: string, action: () => void) => {
    const b = el("button", text) as HTMLButtonElement;
    b.type = "button";
    b.style.cssText =
      "font:inherit;color:#ffbc70;background:#373745;border:1px solid #ffbc70;border-radius:6px;padding:7px 12px;cursor:pointer;pointer-events:auto";
    b.onclick = (e) => {
      e.preventDefault();
      e.stopPropagation();
      action();
    };
    return b;
  };
  const amount = (n: any) =>
    typeof n === "number" ? n.toFixed(4).replace(/(\.\d\d)00$/, "$1") : "—";
  const close = () => {
    if (dialog) dialog.remove();
    dialog = null;
  };
  function details() {
    if (!rows.size) return;
    close();
    const box = (dialog = el("section"));
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-label", label("Transactions", "交易明细"));
    box.style.cssText =
      "position:fixed;z-index:2147483646;top:6%;bottom:6%;left:4%;right:4%;box-sizing:border-box;width:92%;margin:auto;padding:16px;background:#2d2d39;color:white;overflow:auto;-webkit-overflow-scrolling:touch;font:14px/1.55 system-ui;text-align:left;word-break:break-word;pointer-events:auto;user-select:text;-webkit-user-select:text";
    // 旧版 WebView 不支持 CSS min，按竖屏游戏的有效宽度限制弹层。
    box.style.maxWidth =
      Math.floor(Math.min(innerWidth * 0.92, innerHeight * 0.55)) + "px";
    const done = button(label("Back", "返回"), close);
    box.appendChild(done);
    const select = el("select") as HTMLSelectElement;
    select.style.cssText =
      "font:inherit;margin:8px;color:white;background:#373745;padding:6px;max-width:70%";
    select.setAttribute("aria-label", label("Round", "游戏局"));
    rows.forEach((_, key) => {
      const option = el("option", key) as HTMLOptionElement;
      option.value = key;
      select.add(option);
    });
    if (rows.has(selected)) select.value = selected;
    box.appendChild(select);
    if (
      document.querySelector(
        ".e1bab8n3 [data-gtt-ledger], #game-details-view-container [data-gtt-ledger]",
      )
    )
      box.appendChild(
        el(
          "p",
          label(
            "The original replay could not load. These are the saved transactions. Go back to retry.",
            "原版详情资源加载失败。以下是已保存的流水，返回可重试。",
          ),
        ),
      );
    const body = el("div");
    box.appendChild(body);
    const totals = (bet: number, win: number, net: number, change?: number) =>
      label("Bet ", "投注 ") +
      amount(bet) +
      "   " +
      label("Win ", "派彩 ") +
      amount(win) +
      (change == null ? "" : "   " + label("Adjustment ", "调整 ") + amount(change)) +
      "   " +
      label("Profit ", "净盈亏 ") +
      amount(net);
    function render() {
      selected = select.value;
      const r = rows.get(selected);
      body.textContent = "";
      body.appendChild(
        el(
          "h3",
          label("Round ", "游戏局 ") + r.tid + " · " + r.cc + " · " + r.status,
        ),
      );
      if(r.unverified)body.appendChild(el("p",label(
        "Wallet account unavailable. GTT amounts only. Adjustments and final profit are unverified. Reopen History to retry.",
        "钱包账户不可查。以下为 GTT 记录，调整额和最终净盈亏待核对。重新打开历史可重试。")));
      if(summary && typeof summary.adjustment==="number")
        body.appendChild(el("p",label("Selected dates · ","筛选期间 · ")+totals(summary.btba,summary.btwa,summary.btwla,summary.adjustment)));
      body.appendChild(el("p", totals(r.gtba, r.gtwa, r.gtwla, r.adjustment)));
      if (Array.isArray(r.receipts)) {
        const ledger=el("details");
        ledger.appendChild(el("summary",label("Wallet receipts", "钱包收据")+" ("+r.receipts.length+")"));
        for(const x of r.receipts){
          ledger.appendChild(el("hr"));
          ledger.appendChild(el("strong",x.type+" · "+x.status+" · "+amount(x.change)+" "+r.cc));
          ledger.appendChild(el("p",label("Receipt ", "收据 ")+x.receipt_id));
          ledger.appendChild(el("p",label("Transaction ", "交易 ")+x.transaction_id));
          if(x.reference_id)ledger.appendChild(el("p",label("Reference ", "关联原交易 ")+x.reference_id));
          ledger.appendChild(el("p",label("Recorded ", "记录时间 ")+new Date(x.created_ms).toLocaleString()));
          ledger.appendChild(el("p",label("Balance ", "余额 ")+amount(x.before)+" → "+amount(x.after)));
        }
        body.appendChild(ledger);
      }
      for (const s of r.bd) {
        body.appendChild(el("hr"));
        body.appendChild(
          el(
            "strong",
            new Date(s.bt).toLocaleString() + " · " + s.tid + " · " + s.status,
          ),
        );
        body.appendChild(el("p", totals(s.tba, s.win, s.twla)));
        if (s.debit_transaction_id)
          body.appendChild(
            el("p", label("Debit ", "扣款 ") + s.debit_transaction_id),
          );
        if (s.credit_transaction_id)
          body.appendChild(
            el("p", label("Credit ", "派彩 ") + s.credit_transaction_id),
          );
        body.appendChild(
          el(
            "p",
            label("Balance ", "余额 ") +
              [s.balance_before, s.balance_after_bet, s.balance_after]
                .map(amount)
                .join(" → "),
          ),
        );
        if (s.gd) {
          const detail = el("details");
          detail.appendChild(el("summary", label("Game result", "游戏结果")));
          const pre = el("pre", JSON.stringify(s.gd, null, 2));
          pre.style.cssText = "white-space:pre-wrap;overflow-wrap:break-word";
          detail.appendChild(pre);
          body.appendChild(detail);
        }
      }
    }
    select.onchange = render;
    render();
    document.body.appendChild(box);
    done.focus();
  }
  document.addEventListener(
    "keydown",
    (e) => {
      if (dialog && e.key === "Escape") {
        e.stopPropagation();
        close();
      }
    },
    true,
  );
  function selectRow(e: Event) {
    let node = e.target as HTMLElement | null;
    while (node && node !== document.body) {
      if (node.hasAttribute("data-gtt-ledger")) return;
      const row = node.closest(".game-list-item-container");
      const tid =
        row && row.querySelector('[id^="game-list-item-transaction-id-"]');
      if (tid && rows.has(tid.textContent || "")) {
        selected = tid.textContent!;
        return;
      }
      const text = node.textContent || "";
      if (text.length > 180) return;
      const match = Array.from(rows.keys()).filter(
        (k) => text === k || (node!.innerText || "").split(/\s+/).includes(k),
      );
      if (match.length === 1) {
        selected = match[0];
        return;
      }
      node = node.parentElement;
    }
  }
  document.addEventListener("click", selectRow, true);
  document.addEventListener("touchstart", selectRow, true);
  // 第三方验证只适用于供应商签发的交易号。保留页脚位置，在这里打开本局真实收据。
  let generation = 0,
    empty = false;
  function refreshEntry(entry: HTMLButtonElement) {
    entry.disabled = !rows.size;
    entry.style.display = rows.size || empty ? "" : "none";
    const caption =
      (empty
        ? label("No records", "暂无记录")
        : label("Transactions", "交易明细")) +
      (unverified ? label(" · GTT only, adjustments unknown"," · 仅 GTT，调整待核对") : "") +
      (adjustment === null ? "" : " · " + label("Adj. ", "调整 ") + amount(adjustment)) +
      (profit === null
        ? ""
        : " · " + label("Profit ", "净盈亏 ") + amount(profit));
    if (entry.textContent !== caption) entry.textContent = caption;
  }
  // 原版提示可能迟于网络失败事件挂载。出现可操作的原生重试后撤下通用提示。
  function nativeRetry() {
    if (
      document.querySelector(
        "#game-history-container #error-retry-button-container",
      )
    )
      return true;
    return Array.from(document.querySelectorAll(".e1bab8n3")).some(
      (panel) =>
        !!panel.querySelector(".rrcgqzt") ||
        /Retry|重试|重試/.test(panel.textContent || ""),
    );
  }
  function decorate() {
    if (warning && nativeRetry()) {
      warning.remove();
      warning = null;
    }
    // 空结果会移除 bdi，但原组件会复用页脚，必须独立刷新已有入口。
    document.querySelectorAll<HTMLElement>(".b1rlac9c").forEach((parent) => {
      if (!parent.querySelector("#logoAnim")) return;
      parent
        .querySelectorAll<HTMLElement>(".i1wjrjmt,.t12qykt9")
        .forEach((e) => {
          e.style.display = "none";
        });
      let entry = parent.querySelector<HTMLButtonElement>("[data-gtt-ledger]");
      if (!entry) {
        entry = button("", details);
        entry.dataset.gttLedger = "";
        parent.appendChild(entry);
        parent.addEventListener(
          "click",
          (e) => {
            e.preventDefault();
            e.stopPropagation();
            details();
          },
          true,
        );
      }
      refreshEntry(entry);
    });
    document
      .querySelectorAll("bdi,a[href*='verify.pgsoft.com']")
      .forEach((link) => {
        if (!/verify\.pgsoft\.com/i.test(link.textContent || "")) return;
        const bdi = link.closest("bdi");
        const host =
          bdi && bdi.parentElement
            ? bdi.parentElement.parentElement
            : link.parentElement;
        if (!host) return;
        const parent = host.parentElement;
        if (!parent || parent === document.body || parent.matches(".b1rlac9c"))
          return;
        let entry = Array.from(parent.children).find((e) =>
          e.hasAttribute("data-gtt-ledger"),
        ) as HTMLElement | undefined;
        if (!entry) {
          entry = button("", details);
          entry.dataset.gttLedger = "";
          parent.appendChild(entry);
          parent.addEventListener(
            "click",
            (e) => {
              e.preventDefault();
              e.stopPropagation();
              details();
            },
            true,
          );
        }
        host.style.display = "none";
        entry.dataset.gttFooter = "";
      });
    document
      .querySelectorAll<HTMLButtonElement>("[data-gtt-footer]")
      .forEach(refreshEntry);
    // 旧版 History 用另一套列表和详情容器。它的金额列是 Profit，页脚补充累计派彩。
    document
      .querySelectorAll<HTMLElement>(
        "#game-list-view-wrapper .gh-btn-opacity-effect",
      )
      .forEach((link) => {
        const host = link.parentElement;
        if (!host || !/verify\.pgsoft\.com/i.test(link.textContent || ""))
          return;
        let entry = host.querySelector<HTMLButtonElement>("[data-gtt-ledger]");
        if (!entry) {
          for (const child of Array.from(host.children))
            (child as HTMLElement).style.display = "none";
          host.style.height = "48px";
          host.style.textAlign = "center";
          entry = button("", details);
          entry.dataset.gttLedger = "";
          entry.style.marginTop = "5px";
          host.appendChild(entry);
        }
        entry.disabled = !rows.size;
        entry.style.display = rows.size || empty ? "" : "none";
        const caption =
          (empty
            ? label("No records", "暂无记录")
            : label("Transactions", "交易明细")) +
          (win === null ? "" : " · " + label("Win ", "派彩 ") + amount(win)) +
          (unverified ? label(" · GTT only, adjustments unknown"," · 仅 GTT，调整待核对") : "") +
          (adjustment === null ? "" : " · " + label("Adj. ", "调整 ") + amount(adjustment));
        if (entry.textContent !== caption) entry.textContent = caption;
      });
    document
      .querySelectorAll(
        ".e1bab8n3,#game-details-view-container #error-container",
      )
      .forEach((panel) => {
        if (
          !rows.size ||
          !/C1009/.test(panel.textContent || "") ||
          panel.querySelector("[data-gtt-ledger]")
        )
          return;
        const b = button(
          label("View transaction details", "查看交易明细"),
          details,
        );
        b.dataset.gttLedger = "";
        // 原版重试位于面板中部。把补充入口放到面板下沿，避免遮挡重试。
        if (panel.id === "error-container") {
          b.style.cssText +=
            ";position:absolute;top:auto;bottom:4%;left:10%;width:80%;z-index:5;font-size:15px";
        } else {
          b.style.marginTop = "10px";
        }
        panel.appendChild(b);
        if (selected && rows.has(selected) && !dialog) details();
      });
  }
  let scheduled = false;
  function update() {
    if (scheduled) return;
    scheduled = true;
    setTimeout(() => {
      scheduled = false;
      decorate();
    }, 50);
  }
  if (typeof MutationObserver !== "undefined")
    new MutationObserver(update).observe(document.documentElement, {
      childList: true,
      subtree: true,
    });
  else setInterval(decorate, 500);
  function failure() {
    if (warning) return;
    if (nativeRetry()) return;
    const box = (warning = el("div"));
    box.setAttribute("role", "alert");
    box.style.cssText =
      "position:fixed;z-index:2147483647;top:30%;left:10%;right:10%;margin:auto;max-width:340px;text-align:center;padding:16px;color:white;background:#30303c;font:16px system-ui;pointer-events:auto";
    box.appendChild(
      el(
        "p",
        label(
          "History could not be loaded. Reopen the game and try again.",
          "历史记录加载失败，请重新打开游戏后重试。",
        ),
      ),
    );
    box.appendChild(
      button(label("Reload game", "重新加载游戏"), () => location.reload()),
    );
    box.appendChild(
      button(label("Close", "关闭"), () => {
        box.remove();
        warning = null;
      }),
    );
    document.body.appendChild(box);
  }
  function begin(path: string) {
    if (path.includes("BetSummary")) {
      generation++;
      rows.clear();
      selected = "";
      win = null;
      profit = null;
      adjustment = null;
      summary = null; unverified = false;
      empty = false;
      close();
      update();
    }
    return generation;
  }
  function result(path: string, value: any) {
    if (
      !value ||
      !value.dt ||
      value.err ||
      (path.includes("BetSummary")
        ? !("bs" in value.dt)
        : !Array.isArray(value.dt.bh))
    ) {
      const failed = generation;
      setTimeout(() => {
        if (failed === generation) failure();
      }, 600);
      return;
    }
    if (warning) warning.remove();
    warning = null;
    if (path.includes("BetSummary")) {
      empty = !!value.dt.bs && value.dt.bs.bc === 0;
      win = value.dt.bs ? value.dt.bs.btwa : null;
      summary = value.dt.bs; unverified = !!(summary && summary.unverified);
      adjustment = value.dt.bs && typeof value.dt.bs.adjustment === "number" ? value.dt.bs.adjustment : null;
      profit = value.dt.bs ? value.dt.bs.btwla : null;
    } else if (Array.isArray(value.dt.bh)) {
      for (const r of value.dt.bh) rows.set(String(r.tid), r);
    }
    update();
  }
  const match = (input: string) => {
    const u = new URL(input, location.href);
    return u.origin === location.origin &&
      /^\/web-api\/game-proxy\/v2\/Bet(Summary|History)\/Get$/.test(u.pathname)
      ? u.pathname
      : "";
  };
  const open = XMLHttpRequest.prototype.open,
    send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (
    method: string,
    url: string | URL,
    ...args: any[]
  ) {
    (this as any).__historyPath = match(String(url));
    return (open as any).call(this, method, url, ...args);
  };
  XMLHttpRequest.prototype.send = function (body) {
    const path = (this as any).__historyPath;
    if (path) {
      const current = begin(path);
      if (!this.timeout || this.timeout > 20000) this.timeout = 20000;
      const end = () => {
        this.removeEventListener("loadend", end);
        if (current !== generation) return;
        try {
          result(
            path,
            this.status === 200
              ? this.responseType === "json"
                ? this.response
                : JSON.parse(this.responseText)
              : null,
          );
        } catch {
          failure();
        }
      };
      this.addEventListener("loadend", end);
    }
    return send.call(this, body);
  };
  const fetch = window.fetch;
  window.fetch = function (input, init) {
    const path = match(input instanceof Request ? input.url : String(input));
    const response = fetch.call(this, input, init);
    if (path) {
      const current = begin(path);
      const timer = setTimeout(() => {
        if (current === generation) failure();
      }, 20000);
      response
        .then((r) => r.clone().json())
        .then(
          (v) => {
            clearTimeout(timer);
            if (current !== generation) return;
            result(path, v);
          },
          () => {
            clearTimeout(timer);
            if (current !== generation) return;
            failure();
          },
        );
    }
    return response;
  };
}
