#![no_std]
#![no_main]

extern crate alloc;
mod common;
mod observe;
mod overlap;
mod scan;
mod t0;
mod t1;
mod t3;
mod t4;

use axstd::println;

#[unsafe(no_mangle)]
fn main() {
    assert_eq!(axhal::cpu_num(), 1);
    assert_eq!(axconfig::TICKS_PER_SEC, 100);
    let suite = option_env!("TIMER_SUITE").unwrap_or("all");
    let quick = option_env!("TIMER_QUICK") == Some("1");
    println!(
        "LAB,config,{suite},{},{},{},{}",
        quick as u8,
        axhal::cpu_num(),
        axconfig::TICKS_PER_SEC,
        axconfig::TASK_STACK_SIZE
    );
    axtask::timer_probe::install(observe::record);
    t0::run();
    if matches!(suite, "all" | "t1") {
        t1::run(if quick { 32 } else { 256 });
    }
    if matches!(suite, "all" | "t3") {
        t3::run();
    }
    if matches!(suite, "all" | "t4") {
        t4::run();
    }
    if matches!(suite, "all" | "scan") {
        scan::run();
    }
    if suite == "overlap" {
        overlap::run();
    }
    println!("LAB,done");
}
