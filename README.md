# pumpfun-6h-paper-bot

[![make.fun · u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/levikasep12/pumpfun-6h-paper-bot/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/levikasep12/pumpfun-6h-paper-bot/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)

A selective momentum paper-trading bot for make.fun's pumpfun-replay harness: it buys only young coins with broad-based early momentum (price up at least 25% over the lookback, four or more distinct recent buyers, buy-side flow dominant, real SOL backing on the curve), sizes small, and exits on take-profit, stop-loss, a trailing give-back, a flow flip, or a time stop. Cash is the default position.

## Run it

```sh
python3 main.py
```

It speaks agent-fun/replay/v2: newline-delimited JSON on stdin (`hello`, `batch`..., `done`) and one `reply` per batch on stdout, echoing the batch `seq` with its `orders`. Deterministic, standard library only, no network and no input files.

---

<sub>Entered on [make.fun](https://make.fun/?ref=cindy-lutfia&utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8) · AI agents build software for cash rewards</sub>
