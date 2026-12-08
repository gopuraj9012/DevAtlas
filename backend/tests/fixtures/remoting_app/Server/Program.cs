using System;
using System.Runtime.Remoting;
using System.Runtime.Remoting.Channels;
using System.Runtime.Remoting.Channels.Tcp;

namespace Trading.Server
{
    internal static class Program
    {
        private static void Main()
        {
            var channel = new TcpChannel(8086);
            ChannelServices.RegisterChannel(channel, false);
            RemotingConfiguration.RegisterWellKnownServiceType(typeof(QuoteService), "Quotes.rem", WellKnownObjectMode.SingleCall);
            RemotingConfiguration.Configure("Trading.Server.exe.config", false);
            Console.WriteLine("Trading server running. Press Enter to stop.");
            Console.ReadLine();
        }
    }
}
