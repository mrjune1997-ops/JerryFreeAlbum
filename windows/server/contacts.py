"""联系方式里「这两个号码是不是同一个」的唯一实现。

为什么值得单独一个文件
--------------------
同一个号在四个地方会印出来：长图表头（PIL 绘制）、HTML 报价单、
PI 表格（Excel）、以及身份列表那一行摘要（前端 JS）。

它们都要面对同一件事：电话与 WhatsApp 常常就是同一串数字，
两个都印会变成「+86 138… / WA +86 138…」，客户以为要打两个号。

判断「是不是同一个」不能比字符串 —— 同一个号在不同输入法下会是
「+86 138 0000 0000」「+8613800000000」「86-138-0000-0000」。
所以必须先归一成纯数字。这条归一规则一旦某一处写歪（比如忘了丢横杠），
另外三处就会各印一个版本，而单看任何一张单据都发现不了。

各渲染器自己的**标签样式**仍然留在各处（长图是「号 (WhatsApp)」，
PI 是「Tel: 号 (WhatsApp)」），这里只提供事实判断。
"""

from __future__ import annotations

from typing import Optional


def digits(value: Optional[str]) -> str:
    """只留数字。「+86 138 0000 0000」→「8613800000000」。"""
    return "".join(ch for ch in (value or "") if ch.isdigit())


def same_number(a: Optional[str], b: Optional[str]) -> bool:
    """两个号码是不是同一个。

    两边都为空时返回 False：没有号码谈不上「重复」，调用方也不该
    因为这条把两个空行合成一个。
    """
    da, db = digits(a), digits(b)
    return bool(da) and da == db
