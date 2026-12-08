using System;
using System.ServiceModel;

namespace Calc.Host
{
    static class Program
    {
        static void Main()
        {
            using (var host = new ServiceHost(typeof(Greeter)))
            {
                host.Open();
                Console.WriteLine("Greeter running. Press Enter to stop.");
                Console.ReadLine();
            }
        }
    }
}
