---
title: Why I built yet another agent harness
date: 2026-12-01
preamble: How a product called pi-durable sparked a new workflow tool for a whole company
tag: Engineering
draft: false
---
> This blog post is my first adventure into writing in public, so bear with me. Starting a blog in 2026 on a personal website, what could go wrong? Originally, the post was a DM I sent to [Armin Ronacher](https://x.com/mitsuhiko), the CEO of [@earendilworks](https://x.com/earendilworks). I kept the conversational style but added details here and there. Hope you like it.

### The Invite
 
[card](https://x.com/mitsuhiko/status/2126295596277596307?s=20 "the post that triggered it all") 

Hi Armin, Jürgen here.

I’ve been following your endeavours for some time now. I saw your post asking for adventures with pi-durable and thought you’d like to hear my story.

I work as a freelancer for a major bank in Austria. I’ve been using pi as my main driver since the beginning, before it was cool, back when it was called a shitty coding agent ;) Naturally, I follow the development of pi and its ecosystem closely. During a train ride, I read about the release of [pi-durable](https://pi.dev/durable) and started digging into the release notes and features. 

The pi-durable part didn’t make much sense to me initially. But lo and behold, pi supports MCPs now while still keeping the context preload low, thanks to deferred mode and tool_search. And thanks to codemode (seriously, thanks for codemode), tool usage stayed low too. So MCPs are cool now. I already had some extensions and tools to authenticate and communicate with our corporate ecosystem wired into pi (of course NOT as MCP, because the [goat](https://mariozechner.at/posts/2025-11-02-what-if-you-dont-need-mcp/) said so). All of that now needed some serious MCP treatment. 

I started hacking together a QoL improvement tool for my workflows. The concepts and ideas behind pi-durable clicked into place (pi explained to me why pi-durable is cool) and it quickly evolved into a batteries-included harness (think pi + herdr + my custom MCP) with lots of personal flavour, fully themeable and: \*keyword of the month\* malleable. I called it Eddie.

![eddie](eddie.png "Hello World!")

>Before you roll your eyes: this is not a sales pitch. Eddie lives behind corporate firewalls and will never see the light of day as a product. I just like the story, and maybe you can steal some ideas. Malleable, y'know?

### Everyone is building the same shit

But this shit is mine. I spent an ungodly amount of time optimising for token efficiency (we are a bank after all. stuff is expensive), wrote skills that reflect our team workflows and flavours, created more and better tools that handle corporate auth and connect with our system landscape, and made everything malleable so it could potentially be used by any team. The architecture lets the pi-durable sidecar run anywhere, so multi-server support or handoff to other instances is easy to add. Also, thanks to the durable part of pi, there’s no more running around with half-open laptops or typing “pls continue” after a quick hiccup in the VPN connection. Everything just worked, and it was glorious! Local LLM support? Pfft, ask it to create a custom model provider. What works for pi works for Eddie.

### Mods Mods Mods

![From Sidebar!](eddie-sidebar.png#left "From Sidebar")
![To Inbox!](eddie-inbox.png#right "To Inbox!")

Everything was reusable, the architecture clean. I was really happy with how all those concepts fell into place and everything worked out. The self-modification of Eddie worked exceptionally well. With a few prompts, one could swap the whole UI out for their own personal UI elements and generate MCPs on the fly. I even reused the codemode scripts built during the scaffolding of the mods as the glue between the UI and the MCPs. I was so proud of this feature that I even vibe-slopped a launch video to celebrate it.

![Launch Video](eddie-launch-mods.gif "What a tagline!")

To my surprise, adoption took off. People switched away from the classic “Copilot Sidebar in IDE” to my shitty little agent after a presentation and a quick demo. Word got around, and soon teams from all over the company were calling us to ask if “Eddie” could help them out. For example: one team asked whether it could have a look at ancient texts, COBOL code nobody dares to even touch, and generate little tools and UIs that connect to this strange landscape called the mainframe. I’m exaggerating, of course. We still have those wise people speaking this weird tongue, sitting on the mountaintop, who would grace us with their knowledge and advice. But connecting to this island by simply asking? Unheard of! 

Others asked us to find bottlenecks in unfamiliar frameworks, so we dropped the whole folder into Eddie and simply asked. Or to help migrate codebases from X to Y (not Rust, lol), and we kept delivering. DevOps wire their MCPs into Eddie and monitor prod in custom dashboards. Req-Eng write their stories, search for documentation in the bottomless pit called the company wiki and create slides in our corporate design. Developers handle their tasks, analyse issues, and manage PRs with it. It was amazing to see.

### Two-Token Magic Trick

While configuring the system prompt during development, I applied a “magic trick”:

![Two-Token Magic Trick](magic-trick.png "Behold the 'Two-Token Magic Trick'")

When registering with Eddie, I asked for the username and an optional first name and wired this info into the system prompt, so the agent would know who it was talking to. Suddenly everybody loved the agent because it knew their name. Two tokens of input, whole perceptions shifted. So giving a bit of oneself creates an entirely different experience. Of course, most of that stuff is simply agents doing their job, yet surprisingly, even this is still alien technology for a lot of people. Sometimes I forget that there are two timelines: the one where you feel like you are constantly behind and need to keep moving, and the other where people are completely oblivious.

### Do As You Please

And because the architecture and design are so simple, you can easily move the “gist of it” (skills and MCPs) to any harness you like. I even provide a method to install the skills and MCPs into any harness, following industry standards. That also removes the discussion about vendor lock-in and forcing tools upon users. Tiptoe into this world with Eddie, move to whatever you want when ready. Quite cool, tbh.

Long story short: I showed it to my boss, and he was so impressed by it that he’s pushing for a company-wide rollout. So what started out as a train-ride vibe project quickly turned into a fully-fledged harness and a potential company-wide solution within two months. Not bad for a shitty coding tool.

Cheers,
Jürgen

PS: I think that [Armin](https://x.com/mitsuhiko), [Mario](https://x.com/badlogicgames), and their team are a voice of reason in these insane times, so I thank them for that. Be sure to follow them. They build great things.