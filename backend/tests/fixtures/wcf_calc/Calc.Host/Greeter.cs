namespace Calc.Host
{
    public class Greeter : IGreeter
    {
        public string Hello(string name)
        {
            return "Hello, " + name;
        }
    }
}
